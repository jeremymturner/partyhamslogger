"""DX Cluster & Bandmap window: spots flow in from a telnet cluster; click to tune.

Kept apart from the logging window so that one stays uncluttered. The tabs are the
bandmap, a running list of spots, the spot filters, the cluster library, and a console
with the raw cluster text. The window owns the connection; the main window owns the
radio and the entry fields, and supplies the callbacks that act on a spot.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import deque
from collections.abc import Callable, Collection
from datetime import UTC, datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from partyhams.app.cluster_settings import (
    MODE_FILTERS,
    SKIMMERS_MAX,
    SPOT_MINUTES_MAX,
    SPOT_MINUTES_MIN,
    TOLERANCE_MAX_HZ,
    TOLERANCE_MIN_HZ,
    ClusterSettings,
    format_endpoint,
    parse_endpoint,
)
from partyhams.cluster import ClusterClient, LoginDropped, Spot
from partyhams.cluster.bandmap import ALL_MODES, Bandmap, BandmapEntry
from partyhams.cluster.directory import CREDIT, NodeDirectory, NodeStats
from partyhams.cluster.nodes import AR, NODES, ClusterNode, node_for
from partyhams.cluster.pota_spots import fetch_text as fetch_pota_text
from partyhams.cluster.pota_spots import parse_pota_spots
from partyhams.cluster.spot_filter import CONTINENTS, SOURCES, base_call, locate
from partyhams.core.background import run_detached
from partyhams.core.models import Band, Mode, ModeGroup, band_for_freq, mode_group_for
from partyhams.ui import shortcuts as sc
from partyhams.ui import style
from partyhams.ui.bandmap_view import MULT, NEW, WORKED, BandmapView
from partyhams.ui.widgets import make_upper

#: Cap the list and console so a busy cluster can't grow them without bound.
MAX_SPOTS = 300
MAX_CONSOLE_LINES = 500
#: Spots are drawn in batches this often; a skimmer feed can send dozens a second.
REFRESH_MS = 500
_CHECK_TIMEOUT_S = 8.0
#: Check at most this many clusters per click, a few at a time.
MAX_CHECKS, CHECKS_AT_ONCE = 40, 20
#: Don't retry a failed download of the node list sooner than this.
DIRECTORY_RETRY_S = 600.0
#: How often to fetch POTA's spot list while it's in use.
POTA_EVERY_S = 60.0
#: Spots remembered for the list, so changing a filter can bring some back.
MAX_HISTORY = 3000
#: How long, and how often, a node's spots are counted to rate how busy it is.
RATE_WINDOW_S = 300.0
RATE_EVERY_S = 30.0

_COLUMNS = ["Time", "Call", "kHz", "Mode", "Spotter", "Comment"]
_ENTRY_ROLE = int(Qt.ItemDataRole.UserRole)
_NODE_COLUMNS = ["★", "Cluster", "Where", "Uptime", "Users", "Reply", "Spots/min"]
_STAR, _NAME, _WHERE, _UPTIME, _USERS, _REPLY, _RATE = range(7)


class ClusterWindow(QWidget):
    def __init__(
        self,
        login_call: str = "",
        loop: asyncio.AbstractEventLoop | None = None,
        settings: ClusterSettings | None = None,
        bandmap: Bandmap | None = None,
        directory: NodeDirectory | None = None,
        pota_log: bool = False,
        contest_modes: Collection[ModeGroup] | None = None,
    ) -> None:
        super().__init__()
        self.settings = settings or ClusterSettings()
        self.bandmap = bandmap if bandmap is not None else Bandmap()
        self.directory = directory if directory is not None else NodeDirectory()
        self._pota_log = pota_log
        self.fetch_pota: Callable[[], str] = fetch_pota_text
        self._pota_task: asyncio.Task | None = None
        self._pota_tried = float("-inf")  # time.monotonic()
        self._pota_seen: set[int] = set()  # spot ids already in the Spots list
        self._directory_task: asyncio.Task | None = None
        self._directory_tried = float("-inf")  # time.monotonic()
        self._station_call = login_call
        self._loop = loop
        self._client: ClusterClient | None = None
        self._task: asyncio.Task | None = None
        self._check_task: asyncio.Task | None = None
        self._dial: int | None = None
        self._band: Band | None = None
        self._mode = Mode.CW
        self._status_cache: dict[tuple, str] = {}
        self._new_spots: list[BandmapEntry] = []
        self._history: deque[BandmapEntry] = deque(maxlen=MAX_HISTORY)
        self._listing: tuple | None = None  # the filters the Spots list was built with
        self._live_endpoint = ""  # the node we're connected to, or trying
        self._spot_times: deque[float] = deque()
        self._rated_at = 0.0
        self._new_lines: list[str] = []
        self._dirty = False
        self._keep_open_flag = False

        #: Set by the main window. on_work(entry, load) tunes to a spot; on_tune(hz)
        #: tunes to a bare frequency; on_step(direction, mults_only) goes to the next.
        self.on_work: Callable[[BandmapEntry, bool], None] | None = None
        self.on_tune: Callable[[int], None] | None = None
        self.on_step: Callable[[int, bool], None] | None = None
        #: The logging window's emergency stop (Esc) and F-keys, usable from here too.
        self.on_stop: Callable[[], None] | None = None
        self.on_fkey: Callable[[int], None] | None = None
        #: classify(entry) -> WORKED / MULT / NEW for the current log.
        self.classify: Callable[[BandmapEntry], str] = lambda _entry: NEW
        #: Fired when the spots (or what the hint depends on) changed.
        self.on_spots_changed: Callable[[], None] | None = None
        self.on_change_settings: Callable[[ClusterSettings], None] | None = None
        #: Bands the contest uses (labels), for the Spots list. None = all.
        self.allowed_bands: set[str] | None = None
        self.bandmap.contest_modes = frozenset(contest_modes or ALL_MODES)
        self.bandmap.filter = self.settings.spot_filter(login_call, self.pota_on)

        self.setWindowTitle("PartyHams Logger — DX Cluster & Bandmap")
        self.resize(600, 720)

        self._tabs = QTabWidget()
        self._tabs.addTab(self._build_bandmap_tab(), "Bandmap")
        self._tabs.addTab(self._build_spots_tab(), "Spots")
        self._tabs.addTab(self._build_filters_tab(), "Filters")
        self._clusters_tab = self._build_clusters_tab()
        self._tabs.addTab(self._clusters_tab, "Clusters")
        self._tabs.addTab(self._build_console_tab(), "Console")

        self._tabs.currentChanged.connect(lambda *_: self._maybe_refresh_directory())

        self._connect_btn = QPushButton("Connect")
        self._connect_btn.clicked.connect(self._toggle_connect)
        self._status = QLabel("Not connected")
        self._status.setWordWrap(True)
        bottom = QHBoxLayout()
        bottom.addWidget(self._status, stretch=1)
        bottom.addWidget(self._connect_btn)

        layout = QVBoxLayout(self)
        self._pota_note = QLabel()
        self._pota_note.setWordWrap(True)
        layout.addWidget(self._tabs, stretch=1)
        layout.addWidget(self._pota_note)
        layout.addLayout(bottom)

        for spec, direction, mults in sc.SPOT_STEPS:
            shortcut = QShortcut(QKeySequence(spec), self)
            shortcut.activated.connect(lambda d=direction, m=mults: self._step(d, m))

        stop = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        stop.activated.connect(lambda: self.on_stop and self.on_stop())
        for key in range(1, 13):
            shortcut = QShortcut(QKeySequence(getattr(Qt.Key, f"Key_F{key}")), self)
            shortcut.activated.connect(lambda k=key: self.on_fkey and self.on_fkey(k))

        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self._tick)
        self.restyle()
        if not self.pota_on:
            self.bandmap.set_pota([], time.monotonic())  # left from a previous log
        self._show_pota_note("fetching…")
        self._pota_only.setEnabled(self.pota_on)
        self._refresh_map()

    # ------------------------------------------------------------------ #
    # construction
    # ------------------------------------------------------------------ #
    def _build_bandmap_tab(self) -> QWidget:
        tab = QWidget()
        self._band_label = QLabel()
        self._mode_filter = QComboBox()
        for value, label in MODE_FILTERS.items():
            self._mode_filter.addItem(label, value)
        self._mode_filter.setCurrentIndex(self._mode_filter.findData(self.settings.mode_filter))
        self._mode_filter.currentIndexChanged.connect(self._save_settings)
        zoom_out, zoom_in = QPushButton("−"), QPushButton("+")
        self.view = BandmapView()
        for button, steps, tip in ((zoom_out, -1, "Zoom out"), (zoom_in, 1, "Zoom in")):
            button.setFixedWidth(34)
            button.setToolTip(f"{tip} (Ctrl+wheel)")
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(lambda _c=False, s=steps: self.view.zoom(s))
        self.view.on_work = lambda entry, load: self.on_work and self.on_work(entry, load)
        self.view.on_tune = lambda freq: self.on_tune and self.on_tune(freq)
        self.view.on_remove = self._remove
        self.view.on_block = self._block
        top = QHBoxLayout()
        top.addWidget(self._band_label, stretch=1)
        top.addWidget(self._mode_filter)
        top.addWidget(zoom_out)
        top.addWidget(zoom_in)

        self._show_worked = QCheckBox("Show worked")
        self._show_worked.setChecked(self.settings.show_worked)
        self._show_worked.toggled.connect(self._save_settings)
        self._filters_on = QCheckBox("Filters")
        self._filters_on.setToolTip("Turn all the settings on the Filters tab on or off")
        self._filters_on.setChecked(self.settings.filters_on)
        self._filters_on.toggled.connect(self._save_settings)
        self._legend = QLabel()
        foot = QHBoxLayout()
        foot.addWidget(self._legend, stretch=1)
        foot.addWidget(self._filters_on)
        foot.addWidget(self._show_worked)

        layout = QVBoxLayout(tab)
        layout.addLayout(top)
        layout.addWidget(self.view, stretch=1)
        layout.addLayout(foot)
        return tab

    def _build_spots_tab(self) -> QWidget:
        self._table = QTableWidget(0, len(_COLUMNS))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setAlternatingRowColors(True)
        self._table.setShowGrid(False)
        self._table.setToolTip("Double-click a spot to tune to it")
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(len(_COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)
        for col, width in enumerate((58, 84, 72, 52, 84)):
            self._table.setColumnWidth(col, width)
        self._table.cellDoubleClicked.connect(self._on_row_activated)
        return self._table

    def _build_filters_tab(self) -> QWidget:
        tab = QWidget()
        s = self.settings
        self._source = QComboBox()
        for value, label in SOURCES.items():
            self._source.addItem(label, value)
        self._min_skimmers = QSpinBox()
        self._min_skimmers.setRange(1, SKIMMERS_MAX)
        self._min_skimmers.setToolTip(
            "A station heard only by skimmers must be reported by this many different ones.\n"
            "2 or more hides most miscopied calls. Stations a person spotted always show."
        )
        spotter_box, self._spotter_continents = self._continent_grid()
        who = QGroupBox("Who spotted it")
        form = QFormLayout(who)
        form.addRow("Spots from", self._source)
        form.addRow("Skimmers needed", self._min_skimmers)
        form.addRow("Spotted in", spotter_box)

        dx_box, self._dx_continents = self._continent_grid()
        self._hide_own = QCheckBox("Hide my own country")
        self._mults_only = QCheckBox("Only new multipliers")
        self._hide_beacons = QCheckBox("Hide beacons")
        self._pota_only = QCheckBox("Only POTA activators")
        self._pota_only.setToolTip("Only stations on POTA's own spot list")
        self._pota_where = QLineEdit()
        self._pota_where.setPlaceholderText("Anywhere, or e.g. OH MI or US-CA")
        make_upper(self._pota_where)
        self._pota_where.editingFinished.connect(self._save_settings)
        self._contest_bands = QCheckBox("Spots list: only bands this contest uses")
        which = QGroupBox("Which stations")
        form = QFormLayout(which)
        form.addRow("Located in", dx_box)
        form.addRow("Parks in", self._pota_where)
        for box in (
            self._pota_only,
            self._hide_own,
            self._mults_only,
            self._hide_beacons,
            self._contest_bands,
        ):
            form.addRow(box)

        self._blocked_calls, self._blocked_spotters = QLineEdit(), QLineEdit()
        for edit in (self._blocked_calls, self._blocked_spotters):
            edit.setPlaceholderText("Calls, separated by spaces")
            make_upper(edit)
            edit.editingFinished.connect(self._save_settings)
        blocked = QGroupBox("Blocked (or right-click a spot on the bandmap)")
        form = QFormLayout(blocked)
        form.addRow("Stations", self._blocked_calls)
        form.addRow("Spotters", self._blocked_spotters)

        self._minutes = QSpinBox()
        self._minutes.setRange(SPOT_MINUTES_MIN, SPOT_MINUTES_MAX)
        self._minutes.setSuffix(" min")
        self._minutes.setValue(s.spot_minutes)
        self._tolerance = QSpinBox()
        self._tolerance.setRange(TOLERANCE_MIN_HZ, TOLERANCE_MAX_HZ)
        self._tolerance.setSingleStep(50)
        self._tolerance.setPrefix("± ")
        self._tolerance.setSuffix(" Hz")
        self._tolerance.setValue(s.tolerance_hz)
        timing = QFormLayout()
        timing.addRow("Keep spots for", self._minutes)
        timing.addRow("Call hint within", self._tolerance)

        self._filter_count = QLabel()
        clear = QPushButton("Clear filters")
        clear.clicked.connect(self._clear_filters)
        foot = QHBoxLayout()
        foot.addWidget(self._filter_count, stretch=1)
        foot.addWidget(clear)

        self._show_filter_settings()
        self._source.currentIndexChanged.connect(self._save_settings)
        for spin in (self._min_skimmers, self._minutes, self._tolerance):
            spin.valueChanged.connect(self._save_settings)
        for box in (
            self._pota_only,
            self._hide_own,
            self._mults_only,
            self._hide_beacons,
            self._contest_bands,
            *self._spotter_continents.values(),
            *self._dx_continents.values(),
        ):
            box.toggled.connect(self._save_settings)

        layout = QVBoxLayout(tab)
        for part in (who, which, blocked):
            layout.addWidget(part)
        layout.addLayout(timing)
        layout.addStretch(1)
        layout.addLayout(foot)
        return tab

    def _continent_grid(self) -> tuple[QWidget, dict[str, QCheckBox]]:
        """Continent checkboxes; none ticked means anywhere."""
        holder = QWidget()
        grid = QGridLayout(holder)
        grid.setContentsMargins(0, 0, 0, 0)
        boxes = {}
        for i, (code, name) in enumerate(CONTINENTS.items()):
            boxes[code] = QCheckBox(code)
            boxes[code].setToolTip(f"{name}. Tick none for anywhere.")
            grid.addWidget(boxes[code], 0, i)
        return holder, boxes

    def _show_filter_settings(self) -> None:
        """Put the saved filters into the Filters tab's controls."""
        s = self.settings
        self._source.setCurrentIndex(self._source.findData(s.source))
        self._min_skimmers.setValue(s.min_skimmers)
        for boxes, chosen in (
            (self._spotter_continents, s.spotter_continents),
            (self._dx_continents, s.dx_continents),
        ):
            for code, box in boxes.items():
                box.setChecked(code in chosen)
        self._hide_own.setChecked(s.hide_own_country)
        self._mults_only.setChecked(s.mults_only)
        self._pota_only.setChecked(s.pota_only)
        self._pota_where.setText(" ".join(s.pota_locations))
        self._hide_beacons.setChecked(s.hide_beacons)
        self._contest_bands.setChecked(s.contest_bands_only)
        self._blocked_calls.setText(" ".join(s.blocked_calls))
        self._blocked_spotters.setText(" ".join(s.blocked_spotters))

    def _build_clusters_tab(self) -> QWidget:
        tab = QWidget()
        self._search = QLineEdit()
        self._search.setPlaceholderText("Find by name, place or software")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(lambda *_: self._fill_nodes())
        self._region = QComboBox()
        self._region.addItem("Anywhere", "")
        for code, name in CONTINENTS.items():
            self._region.addItem(name, code)
        self._region.setCurrentIndex(self._region.findData(self.settings.node_region))
        self._region.currentIndexChanged.connect(self._region_changed)
        self._check_btn = QPushButton("Check")
        self._check_btn.setToolTip(
            "See which of the clusters listed below answer right now, and how fast (no login)"
        )
        self._check_btn.clicked.connect(self._check_nodes)
        top = QHBoxLayout()
        top.addWidget(self._search, stretch=1)
        top.addWidget(self._region)
        top.addWidget(self._check_btn)

        #: endpoint -> reply time in ms, or None if it didn't answer.
        self._reach: dict[str, int | None] = {}
        self._sort: tuple[int, bool] | None = None  # (column, descending); None = library order
        self._nodes = QTableWidget(0, len(_NODE_COLUMNS))
        self._nodes.setHorizontalHeaderLabels(_NODE_COLUMNS)
        self._nodes.verticalHeader().setVisible(False)
        self._nodes.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._nodes.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._nodes.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._nodes.setAlternatingRowColors(True)
        self._nodes.setShowGrid(False)
        header = self._nodes.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(_WHERE, QHeaderView.ResizeMode.Stretch)
        header.setMinimumSectionSize(28)
        self._nodes.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self._sort_nodes)
        self._nodes.itemSelectionChanged.connect(self._node_selected)
        self._nodes.cellClicked.connect(self._node_clicked)
        self._nodes.cellDoubleClicked.connect(self._node_double_clicked)

        self._use_btn = QPushButton()
        self._use_btn.clicked.connect(lambda: self.connect_to(self.settings.endpoint))
        self._host_field = QLineEdit()
        self._host_field.setPlaceholderText("Add host:port")
        self._host_field.returnPressed.connect(self._add_custom)
        add, self._forget_btn = QPushButton("Add"), QPushButton("Remove")
        add.clicked.connect(self._add_custom)
        self._forget_btn.setToolTip("Remove the selected cluster (only ones you added)")
        self._forget_btn.clicked.connect(self._remove_custom)
        row = QHBoxLayout()
        row.addWidget(self._use_btn)
        row.addWidget(self._host_field, stretch=1)
        row.addWidget(add)
        row.addWidget(self._forget_btn)

        self._login = QLineEdit(self.settings.login)
        self._login.setPlaceholderText(self._station_call or "your callsign")
        make_upper(self._login)
        self._login.editingFinished.connect(self._save_settings)
        self._ask_skimmer = QCheckBox("Ask for skimmer spots")
        self._ask_skimmer.setChecked(self.settings.ask_skimmer)
        self._ask_skimmer.toggled.connect(self._skimmer_toggled)
        self._show_pota = QCheckBox("Show POTA spots from pota.app (with or without a cluster)")
        self._show_pota.setToolTip(
            "Remembered separately for POTA logs, where it starts on, and other logs"
        )
        self._show_pota.setChecked(self.pota_on)
        self._show_pota.toggled.connect(self._pota_toggled)
        self._auto = QCheckBox("Connect when this window opens")
        self._auto.setChecked(self.settings.autoconnect)
        self._auto.toggled.connect(self._save_settings)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.addRow("Log in as", self._login)
        form.addRow(self._ask_skimmer)
        form.addRow(self._show_pota)
        form.addRow(self._auto)

        layout = QVBoxLayout(tab)
        layout.addLayout(top)
        layout.addWidget(self._nodes, stretch=1)
        self._nodes_note = QLabel()
        layout.addWidget(self._nodes_note)
        layout.addLayout(row)
        layout.addLayout(form)
        self._fill_nodes()
        return tab

    def _build_console_tab(self) -> QWidget:
        tab = QWidget()
        self._console = QPlainTextEdit()
        self._console.setReadOnly(True)
        self._console.setMaximumBlockCount(MAX_CONSOLE_LINES)
        self._command = QLineEdit()
        self._command.setPlaceholderText("Type a cluster command and press Enter")
        self._command.returnPressed.connect(self._send_command)
        self._commands = QPlainTextEdit(self.settings.commands)
        self._commands.setPlaceholderText("Optional, one per line. See the cluster's own help.")
        self._commands.setFixedHeight(62)
        self._commands.textChanged.connect(self._save_settings)
        layout = QVBoxLayout(tab)
        layout.addWidget(self._console, stretch=1)
        layout.addWidget(self._command)
        layout.addWidget(QLabel("Send after every login"))
        layout.addWidget(self._commands)
        return tab

    def restyle(self) -> None:
        """Re-apply palette-derived styles after a live theme change."""
        self._legend.setText(
            f"<b style='color:{style.MULT}'>new mult</b> · "
            f"<span style='color:{style.ACCENT}'>workable</span> · "
            f"<s style='color:{style.TEXT_DIM}'>worked</s>"
        )
        self.view.update()

    # ------------------------------------------------------------------ #
    # settings
    # ------------------------------------------------------------------ #
    def _known_nodes(self) -> dict[str, ClusterNode]:
        """Every cluster we can offer, by endpoint: the library, the user's own, then
        the rest of the directory, most reliable first."""
        nodes = {node.endpoint: node for node in NODES}
        for endpoint in self.settings.custom:
            nodes.setdefault(endpoint, node_for(endpoint, "Added by you"))
        described = {name for node in NODES for name in (node.listed_as, node.name)}
        rest = [s for s in self.directory.stats.values() if s.call not in described]
        rest.sort(key=lambda s: (-s.uptime, -(s.users or 0), s.call))
        for stats in rest:
            node = stats.as_node()
            nodes.setdefault(node.endpoint, node)
        for endpoint in (self.settings.endpoint, *self.settings.favorites):
            if parse_endpoint(endpoint) is not None:  # since dropped from the lists
                nodes.setdefault(endpoint, node_for(endpoint))
        return nodes

    def _node(self, endpoint: str) -> ClusterNode:
        return self._known_nodes().get(endpoint) or node_for(endpoint)

    def _stats(self, node: ClusterNode) -> NodeStats | None:
        return self.directory.stats.get(node.listed_as)

    def _region_changed(self, *_args) -> None:
        self.settings.node_region = self._region.currentData()
        self._persist()
        self._fill_nodes()

    def _listed_nodes(self) -> list[ClusterNode]:
        """The clusters matching the search and region, in display order."""
        words = self._search.text().lower().split()
        region = self.settings.node_region
        rows: list[ClusterNode] = []
        for node in self._known_nodes().values():
            continent, country = locate(base_call(node.listed_as or node.name))
            text = f"{node.name} {node.place} {country} {node.software} {node.host}".lower()
            if region and continent and continent != region:
                continue
            if all(word in text for word in words):
                rows.append(node)
        if self._sort is not None:
            column, descending = self._sort
            rows.sort(key=lambda n: self._sort_key(n, column), reverse=descending)
            # Clusters with nothing to compare go last, whichever way it's sorted.
            rows.sort(key=lambda n: self._sort_key(n, column) in ("", -1))
        rows.sort(key=lambda n: n.endpoint not in self.settings.favorites)
        return rows

    def _fill_nodes(self) -> None:
        """Rebuild the cluster table, keeping its place."""
        rows = self._listed_nodes()
        scroll = self._nodes.verticalScrollBar().value()
        self._nodes.blockSignals(True)
        self._nodes.setRowCount(len(rows))
        self._nodes.clearSelection()
        for row, node in enumerate(rows):
            self._fill_node(row, node)
            if node.endpoint == self.settings.endpoint:
                self._nodes.selectRow(row)
        self._nodes.blockSignals(False)
        self._nodes.verticalScrollBar().setValue(scroll)
        self._describe_node()
        note = f"{len(rows)} clusters"
        if self.directory.stats:
            fetched = time.localtime(self.directory.fetched_at)
            when = f"{fetched.tm_mday} {time.strftime('%b', fetched)}"
            note += f" · uptime and users from {CREDIT}, {when}"
        self._nodes_note.setText(note)

    def _fill_node(self, row: int, node: ClusterNode) -> None:
        endpoint = node.endpoint
        live = endpoint == self._live_endpoint
        favorite = endpoint in self.settings.favorites
        rate = self.settings.node_rates.get(endpoint)
        stats = self._stats(node)
        reply, reply_tip = "", "Click “Check” to see if it answers"
        if endpoint in self._reach:
            ms = self._reach[endpoint]
            reply, reply_tip = (f"{ms} ms", "Answered") if ms is not None else ("✗", "No answer")
        up = users = ""
        up_tip = users_tip = f"Not listed by {CREDIT}"
        if stats is not None:
            up, up_tip = f"{stats.uptime}%", f"Up {stats.uptime}% of this month"
            if stats.up_days is not None:
                up_tip += f"; {stats.up_days:,} days since it was last down"
            users = "" if stats.users is None else f"{stats.users:,}"
            users_tip = "People connected"
            if stats.users is None:
                users_tip = "Not known"
                if stats.software == AR:
                    users_tip = "AR-Cluster nodes seem to count their whole network's users"
        about = f"{endpoint}\n{node.software}" if node.software else endpoint
        cells = [
            ("★" if favorite else "☆", "Click to keep this cluster at the top"),
            (f"● {node.name}" if live else node.name, about),
            (node.place, about),
            (up, up_tip),
            (users, users_tip),
            (reply, reply_tip),
            (
                "" if rate is None else str(rate),
                "Spots per minute when you last used it, before your filters",
            ),
        ]
        for col, (value, tip) in enumerate(cells):
            item = QTableWidgetItem(value)
            item.setData(_ENTRY_ROLE, endpoint)
            item.setToolTip(tip)
            self._nodes.setItem(row, col, item)
        if reply == "✗":
            self._nodes.item(row, _REPLY).setForeground(QColor(style.DUPE))
        if stats is not None and stats.uptime < 95:
            self._nodes.item(row, _UPTIME).setForeground(QColor(style.AMBER))
        if live:
            self._nodes.item(row, _NAME).setForeground(QColor(style.MULT))

    # --- the online directory ---
    def _maybe_refresh_directory(self) -> None:
        """Fetch the node list when the Clusters tab is opened, at most once a day."""
        if self._tabs.currentWidget() is not self._clusters_tab or not self.directory.stale():
            return
        if self._loop is None or not self._loop.is_running() or self._directory_task is not None:
            return
        if time.monotonic() - self._directory_tried < DIRECTORY_RETRY_S:
            return
        self._directory_tried = time.monotonic()
        self._directory_task = self._loop.create_task(self._refresh_directory())

    async def _refresh_directory(self) -> None:
        try:
            await run_detached(self.directory.refresh)
        except (OSError, ValueError) as exc:  # offline, or the site changed
            self._nodes_note.setText(f"Couldn't get uptimes from {CREDIT}: {exc}")
        else:
            self._fill_nodes()
        finally:
            self._directory_task = None

    def _sort_key(self, node: ClusterNode, column: int) -> str | int:
        if column == _REPLY:
            ms = self._reach.get(node.endpoint)
            return -1 if ms is None else ms
        if column == _RATE:
            return self.settings.node_rates.get(node.endpoint, -1)
        if column in (_UPTIME, _USERS):
            stats = self._stats(node)
            value = stats and (stats.uptime if column == _UPTIME else stats.users)
            return -1 if value is None else value
        return (node.name if column == _NAME else node.place).lower()

    def _sort_nodes(self, column: int) -> None:
        if column == _STAR:
            self._sort = None  # back to the library's order
        elif self._sort is not None and self._sort[0] == column:
            self._sort = (column, not self._sort[1])
        else:
            self._sort = (column, column in (_UPTIME, _USERS, _RATE))  # best first
        self._fill_nodes()

    def _describe_node(self) -> None:
        """Enable what applies to the selected cluster."""
        node = self._node(self.settings.endpoint)
        self._use_btn.setText(f"Connect to {node.name}")
        self._forget_btn.setEnabled(self.settings.endpoint in self.settings.custom)
        self._ask_skimmer.setEnabled(bool(node.skimmer_on))
        self._ask_skimmer.setToolTip(
            f"{node.name} sends only people's spots until asked for skimmer ones"
            if node.skimmer_on
            else f"{node.name} has no known command for this; it may already send them"
        )

    def _node_selected(self) -> None:
        items = self._nodes.selectedItems()
        if items:
            self.settings.endpoint = items[0].data(_ENTRY_ROLE)
            self._persist()
            self._describe_node()

    def _node_clicked(self, row: int, column: int) -> None:
        if column != _STAR:
            return
        endpoint = self._nodes.item(row, column).data(_ENTRY_ROLE)
        favorites = self.settings.favorites
        if endpoint in favorites:
            favorites.remove(endpoint)
        else:
            favorites.append(endpoint)
        self._persist()
        self._fill_nodes()

    def _node_double_clicked(self, row: int, column: int) -> None:
        if column != _STAR:
            self.connect_to(self._nodes.item(row, column).data(_ENTRY_ROLE))

    def _clear_filters(self) -> None:
        """Back to showing everything (timing and blocked calls are kept)."""
        s, plain = self.settings, ClusterSettings()
        s.source, s.min_skimmers = plain.source, plain.min_skimmers
        s.spotter_continents, s.dx_continents = [], []
        s.pota_only, s.pota_locations = False, []
        s.hide_own_country = s.mults_only = s.hide_beacons = s.contest_bands_only = False
        widgets = [
            self._source,
            self._min_skimmers,
            self._pota_only,
            self._hide_own,
            self._mults_only,
            self._hide_beacons,
            self._contest_bands,
            *self._spotter_continents.values(),
            *self._dx_continents.values(),
        ]
        for widget in widgets:  # change them all, then apply once
            widget.blockSignals(True)
        self._show_filter_settings()
        for widget in widgets:
            widget.blockSignals(False)
        self._save_settings()

    def _block(self, entry: BandmapEntry, spotter: bool) -> None:
        edit = self._blocked_spotters if spotter else self._blocked_calls
        call = base_call(entry.spotter) if spotter else entry.call
        if call not in edit.text().split():
            edit.setText(f"{edit.text()} {call}".strip())
        self._filters_on.setChecked(True)
        self._save_settings()

    def _save_settings(self, *_args) -> None:
        s = self.settings
        s.login = self._login.text().strip().upper()
        s.commands = self._commands.toPlainText()
        s.ask_skimmer = self._ask_skimmer.isChecked()
        s.autoconnect = self._auto.isChecked()
        s.spot_minutes = self._minutes.value()
        s.tolerance_hz = self._tolerance.value()
        s.mode_filter = self._mode_filter.currentData()
        s.show_worked = self._show_worked.isChecked()
        s.filters_on = self._filters_on.isChecked()
        s.source = self._source.currentData()
        s.min_skimmers = self._min_skimmers.value()
        s.spotter_continents = [c for c, b in self._spotter_continents.items() if b.isChecked()]
        s.dx_continents = [c for c, b in self._dx_continents.items() if b.isChecked()]
        s.hide_own_country = self._hide_own.isChecked()
        s.mults_only = self._mults_only.isChecked()
        s.pota_only = self._pota_only.isChecked()
        s.pota_locations = self._pota_where.text().upper().replace(",", " ").split()
        s.hide_beacons = self._hide_beacons.isChecked()
        s.contest_bands_only = self._contest_bands.isChecked()
        s.blocked_calls = self._blocked_calls.text().upper().replace(",", " ").split()
        s.blocked_spotters = [
            base_call(c) for c in self._blocked_spotters.text().replace(",", " ").split()
        ]
        self._apply_filter()
        self._persist()

    def _apply_filter(self) -> None:
        s = self.settings
        self.bandmap.filter = s.spot_filter(self._station_call, self.pota_on)
        self._refresh_map()
        listing = (self.bandmap.filter, s.filters_on, s.mults_only, s.contest_bands_only)
        if listing != self._listing:
            self._listing = listing
            self._refill_list()

    def _refill_list(self) -> None:
        self._table.setRowCount(0)
        self._add_rows(list(self._history))

    def _persist(self) -> None:
        if self.on_change_settings is not None:
            self.on_change_settings(self.settings)

    def _add_custom(self) -> None:
        endpoint = parse_endpoint(self._host_field.text())
        if endpoint is None:
            self._set_status("Enter a cluster as host:port, e.g. dxc.example.net:7300")
            return
        text = format_endpoint(*endpoint)
        if text not in self._known_nodes():
            self.settings.custom.append(text)
        self.settings.endpoint = text
        self._host_field.clear()
        self._search.clear()
        self._fill_nodes()
        self._persist()

    def _remove_custom(self) -> None:
        endpoint = self.settings.endpoint
        if endpoint not in self.settings.custom:
            return
        self.settings.custom.remove(endpoint)
        if endpoint in self.settings.favorites:
            self.settings.favorites.remove(endpoint)
        self.settings.endpoint = ClusterSettings().endpoint
        self._fill_nodes()
        self._persist()

    def _check_nodes(self) -> None:
        if self._loop is None or not self._loop.is_running() or self._check_task is not None:
            return
        self._check_btn.setEnabled(False)
        self._check_btn.setText("Checking…")
        self._check_task = self._loop.create_task(self._do_check_nodes())

    async def _do_check_nodes(self) -> None:
        slots = asyncio.Semaphore(CHECKS_AT_ONCE)

        async def reply_ms(endpoint: str) -> int | None:
            node = node_for(endpoint)
            async with slots:
                started = time.monotonic()
                try:
                    _reader, writer = await asyncio.wait_for(
                        asyncio.open_connection(node.host, node.port), _CHECK_TIMEOUT_S
                    )
                except (OSError, TimeoutError, ValueError):  # ValueError: not a legal host name
                    return None
                writer.close()
                return round((time.monotonic() - started) * 1000)

        try:
            endpoints = [node.endpoint for node in self._listed_nodes()]
            results = await asyncio.gather(*map(reply_ms, endpoints[:MAX_CHECKS]))
            self._reach.update(zip(endpoints, results, strict=False))
            self._fill_nodes()
            if len(endpoints) > MAX_CHECKS:
                self._set_status(
                    f"Checked the first {MAX_CHECKS}. Search or pick a region to check others."
                )
        finally:
            self._check_task = None
            self._check_btn.setText("Check")
            self._check_btn.setEnabled(True)

    # ------------------------------------------------------------------ #
    # connection
    # ------------------------------------------------------------------ #
    @property
    def connected(self) -> bool:
        """Connected, or trying to be."""
        return self._task is not None

    def set_station_call(self, call: str) -> None:
        """The log's station call, used by the next login unless one is set here."""
        if call == self._station_call:
            return
        self._station_call = call
        self._login.setPlaceholderText(call or "your callsign")
        self._apply_filter()  # it hides our own call, and perhaps our country

    def _toggle_connect(self) -> None:
        if self.connected:
            self.disconnect_cluster()
        else:
            self.connect_cluster()

    def connect_to(self, endpoint: str) -> None:
        """Connect to a node, leaving the current one if it's different."""
        if self.connected and endpoint == self._live_endpoint:
            return
        self.disconnect_cluster()
        self.settings.endpoint = endpoint
        self._persist()
        self.connect_cluster()

    def _skimmer_toggled(self, on: bool) -> None:
        """Remember the choice, and tell the node now if we're connected."""
        self._save_settings()
        node = self._node(self._live_endpoint) if self._live_endpoint else None
        if node is None or self._client is None or not self._client.logged_in:
            return
        if self._client.commands_due:
            return  # still logging in: it goes, or doesn't, with the other commands
        command = node.skimmer_on if on else node.skimmer_off
        if command:
            self._send(command)

    def connect_cluster(self) -> None:
        if self.connected:
            return
        if self._loop is None or not self._loop.is_running():
            self._set_status("No event loop, so can't connect")
            return
        login = self.settings.login or self._station_call
        if not login:
            self._set_status("Enter the callsign to log in with (Clusters tab)")
            return
        node = self._node(self.settings.endpoint)
        host, port = node.host, node.port

        def commands() -> list[str]:
            ask = [node.skimmer_on] if self.settings.ask_skimmer else []
            return [*ask, *self.settings.commands.splitlines()]

        client = ClusterClient(
            host,
            port,
            login,
            on_spot=self._on_spot,
            on_line=self._new_lines.append,
            commands=commands,
        )
        # A client being replaced must not overwrite the new one's status.
        client.on_status = lambda text: self._client is client and self._set_status(text)
        self._client = client
        self._live_endpoint = node.endpoint
        self._spot_times.clear()
        self._rated_at = time.monotonic()
        self._fill_nodes()
        self._set_status(f"Connecting to {host}:{port}…")
        self._connect_btn.setText("Disconnect")
        self._timer.start()
        self._task = self._loop.create_task(self._run_client(client))

    async def _run_client(self, client: ClusterClient) -> None:
        try:
            await client.run_forever()
        except LoginDropped as exc:
            if self._client is client:
                self.disconnect_cluster()
                self._set_status(str(exc))
        except Exception as exc:  # noqa: BLE001 - surface, never crash the UI
            if self._client is client:
                self.disconnect_cluster()
                self._set_status(f"Cluster error: {exc}")

    def disconnect_cluster(self) -> None:
        client, task = self._client, self._task
        self._rate_node()
        self._client = self._task = None
        self._live_endpoint = ""
        self._fill_nodes()
        if client is not None and self._loop is not None and self._loop.is_running():
            self._loop.create_task(client.disconnect())
        if task is not None:
            with contextlib.suppress(RuntimeError):
                task.cancel()
        self._connect_btn.setText("Connect")
        if client is not None:
            self._set_status("Disconnected")

    def _send_command(self) -> None:
        text = self._command.text().strip()
        if not text or self._loop is None:
            return
        if self._client is None or not self._client.logged_in:
            self._set_status("Connect first, then send commands")
            return
        self._command.clear()
        self._send(text)

    def _send(self, text: str) -> None:
        self._console.appendPlainText(f"> {text}")
        self._loop.create_task(self._do_send(self._client, text))

    def _rate_node(self) -> None:
        """Note how many spots a minute the node is sending, once there's enough to go on."""
        client, now = self._client, time.monotonic()
        self._rated_at = now
        while self._spot_times and now - self._spot_times[0] > RATE_WINDOW_S:
            self._spot_times.popleft()
        if client is None or not client.logged_in or now - client.login_at < 60:
            return
        minutes = min(now - client.login_at, RATE_WINDOW_S) / 60
        count = sum(t >= client.login_at for t in self._spot_times)  # not before a reconnect
        self.settings.node_rates[self._live_endpoint] = round(count / minutes)
        self._persist()

    async def _do_send(self, client: ClusterClient, text: str) -> None:
        with contextlib.suppress(OSError):  # the read loop reports the drop
            await client.send(text)

    def _set_status(self, message: str) -> None:
        self._status.setText(message)

    # ------------------------------------------------------------------ #
    # opening and closing
    # ------------------------------------------------------------------ #
    def open(self, connect: bool = False) -> None:
        self.settings.window_open = True
        self._persist()
        self._timer.start()
        self.show()
        self._maybe_refresh_directory()  # if it was left on the Clusters tab
        if connect or self.settings.autoconnect:
            self.connect_cluster()

    def shut_down(self) -> bool:
        """Close because the log or app is closing: the window is remembered as open.
        Returns whether the cluster was connected."""
        connected = self.connected
        self._keep_open_flag = True
        self.close()
        return connected

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt API
        """Closing the window leaves the cluster."""
        self.disconnect_cluster()
        self._timer.stop()
        for task in (self._check_task, self._directory_task, self._pota_task):
            if task is not None:
                task.cancel()
        if not self._keep_open_flag:
            self.settings.window_open = False
            self._persist()
        event.accept()
        if self.on_spots_changed is not None:
            QTimer.singleShot(0, self.on_spots_changed)  # once hidden, drop the hint

    # ------------------------------------------------------------------ #
    # POTA's own spots
    # ------------------------------------------------------------------ #
    @property
    def pota_on(self) -> bool:
        s = self.settings
        return s.pota_in_pota_logs if self._pota_log else s.pota_in_other_logs

    def _pota_toggled(self, on: bool) -> None:
        if self._pota_log:
            self.settings.pota_in_pota_logs = on
        else:
            self.settings.pota_in_other_logs = on
        self._persist()
        if on:
            self._pota_tried = float("-inf")  # fetch on the next tick
        else:
            self.bandmap.set_pota([], time.monotonic())
            self._dirty = True
        self._pota_only.setEnabled(on)
        self._apply_filter()  # "only POTA" counts only while there are POTA spots
        self._show_pota_note("fetching…")

    def _show_pota_note(self, text: str) -> None:
        self._pota_note.setText(f"POTA: {text}")
        self._pota_note.setVisible(self.pota_on)

    def _poll_pota(self) -> None:
        if not self.pota_on or self._pota_task is not None:
            return
        if self._loop is None or not self._loop.is_running():
            return
        if time.monotonic() - self._pota_tried >= POTA_EVERY_S:
            self._pota_tried = time.monotonic()
            self._pota_task = self._loop.create_task(self._refresh_pota())

    async def _refresh_pota(self) -> None:
        try:
            text = await run_detached(self.fetch_pota)
            spots = parse_pota_spots(text, datetime.now(UTC))
        except (OSError, ValueError) as exc:  # keep what we have until it expires
            self._show_pota_note(f"couldn't get spots ({exc})")
            return
        finally:
            self._pota_task = None
        if not self.pota_on:
            return  # turned off meanwhile
        entries = self.bandmap.set_pota(spots, time.monotonic())
        fresh = [e for spot_id, e in entries.items() if spot_id not in self._pota_seen]
        self._pota_seen = set(entries)
        self._new_spots.extend(sorted(fresh, key=lambda e: e.heard))
        self._status_cache.clear()  # a station may have moved to another park
        self._dirty = True
        count = len({e.call for e in entries.values()})
        plural = "" if count == 1 else "s"
        when = time.strftime("%H%MZ", time.gmtime())
        self._show_pota_note(f"{count} activator{plural} at {when}")

    # ------------------------------------------------------------------ #
    # spots
    # ------------------------------------------------------------------ #
    def _on_spot(self, spot: Spot) -> None:
        entry = self.bandmap.add(spot, time.monotonic())
        if entry is None:
            return
        self._new_spots.append(entry)
        self._spot_times.append(entry.heard)
        self._dirty = True

    def _tick(self) -> None:
        """Draw what arrived since the last tick and drop stale spots."""
        self._poll_pota()
        if self._new_lines:
            lines = self._new_lines[-MAX_CONSOLE_LINES:]
            self._new_lines.clear()
            self._console.appendPlainText("\n".join(lines))
        if self.bandmap.expire(time.monotonic(), self.settings.spot_minutes * 60):
            self._dirty = True
        if self.connected and time.monotonic() - self._rated_at >= RATE_EVERY_S:
            self._rate_node()
            self._fill_nodes()
        if self._dirty:
            self._dirty = False
            self._history.extend(self._new_spots)
            self._add_rows(self._new_spots)
            self._new_spots.clear()
            self._refresh_map()
            if self.on_spots_changed is not None:
                self.on_spots_changed()

    def _listed(self, entry: BandmapEntry) -> BandmapEntry | None:
        """The entry as the Spots list should show it, or None to leave it out."""
        shown = self.bandmap.filter.apply(entry)
        if shown is None or shown.latest is not entry.latest:
            return None  # hidden, or this particular spot came from an unwanted spotter
        s = self.settings
        if s.filters_on:
            if s.contest_bands_only and self.allowed_bands and entry.band not in self.allowed_bands:
                return None
            if s.mults_only and self.status_of(entry) != MULT:
                return None
        return shown

    def _add_rows(self, spots: list[BandmapEntry]) -> None:
        now = time.monotonic()
        wanted: list[BandmapEntry] = []
        for entry in reversed(spots):  # the newest that fit in the list
            shown = self._listed(entry)
            if shown is not None:
                wanted.append(shown)
                if len(wanted) == MAX_SPOTS:
                    break
        for entry in reversed(wanted):
            heard = time.gmtime(time.time() - (now - entry.heard))
            values = [
                time.strftime("%H%MZ", heard),
                entry.call,
                f"{entry.freq_hz / 1000:.1f}",
                entry.mode.value,
                entry.spotter,
                f"{entry.park.ref}  {entry.comment}" if entry.park else entry.comment,
            ]
            self._table.insertRow(0)  # newest on top
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(_ENTRY_ROLE, entry)
                self._table.setItem(0, col, item)
            color = {MULT: style.MULT, WORKED: style.TEXT_DIM}.get(self.status_of(entry))
            if color:
                self._table.item(0, 1).setForeground(QColor(color))
        self._table.setRowCount(min(self._table.rowCount(), MAX_SPOTS))

    def _on_row_activated(self, row: int, _col: int) -> None:
        item = self._table.item(row, 0)
        if item is not None and self.on_work is not None:
            self.on_work(item.data(_ENTRY_ROLE), True)

    def _remove(self, entry: BandmapEntry) -> None:
        self.bandmap.remove(entry)
        self._refresh_map()
        if self.on_spots_changed is not None:
            self.on_spots_changed()

    def status_of(self, entry: BandmapEntry) -> str:
        """WORKED / MULT / NEW, cached until the log changes."""
        if entry.key not in self._status_cache:
            self._status_cache[entry.key] = self.classify(entry)
        return self._status_cache[entry.key]

    def log_changed(self) -> None:
        self._status_cache.clear()
        self._refresh_map()
        if self.settings.filters_on and self.settings.mults_only:
            self._refill_list()

    # ------------------------------------------------------------------ #
    # following the radio
    # ------------------------------------------------------------------ #
    def set_dial(self, freq_hz: int, mode: Mode, live: bool) -> None:
        """Follow the radio. ``live`` is False with no CAT radio, when only the band
        and mode are known and there is no dial to mark."""
        dial = freq_hz if live else None
        band = band_for_freq(freq_hz)
        if (dial, band, mode) == (self._dial, self._band, self._mode):
            return
        refilter = band != self._band or mode_group_for(mode) != mode_group_for(self._mode)
        self._dial, self._band, self._mode = dial, band, mode
        self.bandmap.radio_group = mode_group_for(mode)
        if refilter:
            self._refresh_map()
        else:
            self.view.set_dial(dial, self.settings.tolerance_hz)

    def _group_filter(self) -> ModeGroup | None:
        choice = self.settings.mode_filter
        if choice == "all":
            return None
        return mode_group_for(self._mode) if choice == "radio" else ModeGroup(choice)

    def entries(self) -> list[BandmapEntry]:
        """The spots on the current band that pass the mode filter, by frequency."""
        if self._band is None:
            return []
        entries = self.bandmap.entries(self._band.label, self._group_filter())
        if self.settings.filters_on and self.settings.mults_only:
            entries = [e for e in entries if self.status_of(e) == MULT]
        return entries

    def _refresh_map(self) -> None:
        shown = [(e, self.status_of(e)) for e in self.entries()]
        if not self.settings.show_worked:
            shown = [(e, s) for e, s in shown if s != WORKED]
        self.view.set_dial(self._dial, self.settings.tolerance_hz)
        self.view.set_band(self._band)
        self.view.set_entries(shown)
        label = self._band.label if self._band else "—"
        total = self.bandmap.total(self._band.label, self._group_filter()) if self._band else 0
        count = f"{len(shown)} of {total}" if len(shown) < total else str(total)
        self._band_label.setText(f"<b>{label}</b> · {count} spots")
        self._filter_count.setText(f"Showing {count} spots on {label}")

    def _step(self, direction: int, mults_only: bool) -> None:
        if self.on_step is not None:
            self.on_step(direction, mults_only)
