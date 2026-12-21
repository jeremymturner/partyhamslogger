"""The Statistics window: live, user-built dashboards over the log.

A window of its own. The app owns it, not the logging window, so it can sit on
another screen, and it stays put when you switch logs (:meth:`set_session`).

It redraws a moment after the log changes, however the QSO arrived. Bursts (a full
sync from a peer) are gathered into one redraw, and a slow redraw waits longer
before the next, so it never holds up logging.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime

from PySide6.QtCore import QByteArray, QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QHideEvent, QKeySequence, QShortcut, QShowEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from partyhams.app.session import LogSession
from partyhams.stats.data import TIME, Dataset, day_label
from partyhams.stats.views import (
    GRID_COLUMNS,
    WINDOWS,
    Dashboard,
    PanelSpec,
    StatsSettings,
    starter_dashboards,
)
from partyhams.ui import style
from partyhams.ui.stats_charts import ColorBook
from partyhams.ui.stats_editor import PanelEditor, PickValuesDialog
from partyhams.ui.stats_panel import PanelView, describe_filters

REFRESH_MS = 100  # after a QSO: quick, but one redraw for a burst of them
CLOCK_MS = 1000
CLOCK_REDRAW_S = 5  # "last hour" moves on even when nothing is logged
ROW_HEIGHT = 128  # the least a panel's height unit gets; spare room is shared out
NARROW = 760  # below this, two columns


def pack(sizes: list[tuple[int, int]], columns: int) -> list[tuple[int, int, int, int]]:
    """Place ``(width, height)`` boxes on a grid, each in the first gap it fits, as
    ``(row, column, height, width)``."""
    taken: set[tuple[int, int]] = set()
    out = []
    for width, height in sizes:
        width = min(width, columns)
        row = 0
        while True:
            col = next(
                (
                    c
                    for c in range(columns - width + 1)
                    if not any(
                        (row + y, c + x) in taken for y in range(height) for x in range(width)
                    )
                ),
                None,
            )
            if col is not None:
                break
            row += 1
        taken |= {(row + y, col + x) for y in range(height) for x in range(width)}
        out.append((row, col, height, width))
    return out


def ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s ago"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 172_800:
        return f"{seconds // 3600} h {seconds % 3600 // 60} min ago"
    return f"{seconds // 86_400} days ago"


class StatisticsWindow(QWidget):
    def __init__(self, settings: StatsSettings | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Statistics — PartyHams Logger")
        self.setWindowIcon(style.app_icon())
        self.settings = settings or StatsSettings()
        #: Set by the app: on_change_settings(settings) persists them.
        self.on_change_settings: Callable[[StatsSettings], None] | None = None
        self.clock: Callable[[], float] = time.time  # replaceable, for tests
        self.session: LogSession | None = None
        self.data = Dataset()
        self.filters: dict[str, list] = {}  # for every dashboard, until cleared
        self._book = ColorBook()
        self._panels: list[PanelView] = []
        self._dialog: QDialog | None = None
        self._paused_at: float | None = None
        self._drawn_at = 0.0
        self._columns = GRID_COLUMNS
        self._places: list[tuple[int, int, int, int]] = []
        self._quitting = False

        self._summary = QLabel()
        self._summary.setTextFormat(Qt.TextFormat.RichText)
        self._summary.setWordWrap(True)
        self._last = QLabel()
        self._pause = QPushButton("Pause")
        self._pause.setCheckable(True)
        self._pause.setToolTip("Hold the numbers still. Nothing is missed: they catch up after.")
        self._pause.toggled.connect(self._set_paused)
        top = QHBoxLayout()
        top.addWidget(self._summary, 1)
        top.addWidget(self._last)
        top.addWidget(self._pause)

        self._tabs = QTabBar()
        self._tabs.setMovable(True)
        self._tabs.setExpanding(False)
        self._tabs.setDrawBase(False)
        self._tabs.setElideMode(Qt.TextElideMode.ElideNone)
        self._tabs.currentChanged.connect(self._tab_changed)
        self._tabs.tabMoved.connect(self._tab_moved)
        self._tabs.tabBarDoubleClicked.connect(lambda _i: self.rename_dashboard())
        self._board_btn = QToolButton()
        self._board_btn.setText("Dashboards ▾")
        self._board_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self)
        menu.addAction("New Dashboard…", self.new_dashboard)
        menu.addAction("Duplicate This One", self.duplicate_dashboard)
        menu.addAction("Rename…", self.rename_dashboard)
        menu.addAction("Delete…", self.delete_dashboard)
        menu.addSeparator()
        starters = menu.addMenu("Add a Starter Dashboard")
        for n, board in enumerate(starter_dashboards()):
            starters.addAction(board.name.replace("&", "&&"), lambda i=n: self.add_starter(i))
        starters.addSeparator()
        starters.addAction("All of Them", self.restore_starters)
        self._board_btn.setMenu(menu)
        tabs = QHBoxLayout()
        tabs.addWidget(self._tabs, 1)
        tabs.addWidget(self._board_btn)

        self._range = QComboBox()
        for key, (label, _seconds) in WINDOWS.items():
            self._range.addItem(label, key)
        self._range.setToolTip("The time range of every panel that doesn't set its own")
        self._range.currentIndexChanged.connect(self._range_changed)
        self._filter_btn = QToolButton()
        self._filter_btn.setText("Filter ▾")
        self._filter_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._filter_btn.setToolTip("Show only some operators, bands, sections…")
        self._filter_menu = QMenu(self)
        self._filter_menu.aboutToShow.connect(self._build_filter_menu)
        self._filter_btn.setMenu(self._filter_menu)
        self._chips = QHBoxLayout()
        self._add = QPushButton("Add Panel…")
        self._add.clicked.connect(self.add_panel)
        bar = QHBoxLayout()
        bar.addWidget(self._range)
        bar.addWidget(self._filter_btn)
        bar.addLayout(self._chips)
        bar.addStretch(1)
        bar.addWidget(self._add)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.addLayout(top)
        layout.addLayout(tabs)
        layout.addLayout(bar)
        layout.addWidget(self._scroll, 1)

        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(REFRESH_MS)
        self._soon.timeout.connect(self.refresh)
        self._ticker = QTimer(self)
        self._ticker.setInterval(CLOCK_MS)
        self._ticker.timeout.connect(self._tick)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Close), self, self.close)

        self.resize(1180, 820)
        self.setMinimumSize(420, 320)
        if self.settings.geometry:
            self.restoreGeometry(QByteArray.fromBase64(self.settings.geometry.encode()))
        self.restyle()
        self._fill_tabs()

    # ------------------------------------------------------------------ #
    # lifecycle
    # ------------------------------------------------------------------ #
    def set_session(self, session: LogSession | None) -> None:
        """Follow ``session`` (a log was opened), or nothing (it's being closed)."""
        if self.session is not None:
            self.session.remove_listener(self._log_changed)
        self.session = session
        self.data = Dataset()
        self.filters = {}  # they name this log's operators and sections
        self._pause.setChecked(False)
        self._fill_chips()
        if session is not None:
            session.add_listener(self._log_changed)
            if self.isVisible():
                self.refresh()

    def open(self) -> None:
        self.settings.window_open = True
        self._persist()
        self.show()
        self.raise_()
        self.activateWindow()

    def shut_down(self) -> None:
        """Close with the app, remembering that the window was open."""
        self._quitting = True
        self.set_session(None)
        self.close()

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self._ticker.start()
        self.refresh()

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802 - Qt API
        super().hideEvent(event)
        self._ticker.stop()
        self._soon.stop()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt API
        self.settings.geometry = bytes(self.saveGeometry().toBase64()).decode()
        if not self._quitting:
            self.settings.window_open = False
        self._persist()
        event.accept()

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802 - Qt API
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and not self.isMinimized():
            self._log_changed()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._last.setVisible(self.width() >= NARROW)
        columns = GRID_COLUMNS if self.width() >= NARROW else 2
        if columns != self._columns:
            self._columns = columns
            self._lay_out()

    def _persist(self) -> None:
        if self.on_change_settings is not None:
            self.on_change_settings(self.settings)

    def restyle(self) -> None:
        """Re-apply colours after a live theme or font change."""
        self._last.setStyleSheet(f"color: {style.TEXT_DIM};")
        self._tabs.setStyleSheet(
            f"QTabBar::tab {{ background: transparent; color: {style.TEXT_DIM};"
            f" padding: 7px 14px; border-bottom: 2px solid transparent; }}"
            f"QTabBar::tab:hover {{ color: {style.TEXT}; }}"
            f"QTabBar::tab:selected {{ color: {style.TEXT}; font-weight: 600;"
            f" border-bottom: 2px solid {style.ACCENT}; }}"
        )
        quiet = (
            f"background: {style.BG_INPUT}; color: {style.TEXT};"
            f" border: 1px solid {style.BORDER}; border-radius: 5px;"
        )
        for button in (self._board_btn, self._filter_btn):
            button.setStyleSheet(
                f"QToolButton {{ {quiet} padding: 6px 10px; }}"
                f"QToolButton:hover {{ border-color: {style.ACCENT}; }}"
                f"QToolButton::menu-indicator {{ image: none; }}"
            )
        self._pause.setStyleSheet(
            f"QPushButton {{ {quiet} padding: 5px 12px; }}"
            f"QPushButton:hover {{ border-color: {style.ACCENT}; }}"
            f"QPushButton:checked {{ background: {style.AMBER}; color: {style.BG_DARK}; }}"
        )
        for panel in self._panels:
            panel.restyle()
        self._fill_chips()
        if self.isVisible():
            self.refresh()

    # ------------------------------------------------------------------ #
    # staying live
    # ------------------------------------------------------------------ #
    def _log_changed(self) -> None:
        if self.isVisible() and not self.isMinimized() and not self._soon.isActive():
            self._soon.start()

    def _now(self) -> float:
        clock = self._paused_at if self._paused_at is not None else self.clock()
        return self.data.as_of(clock)

    def _set_paused(self, on: bool) -> None:
        self._paused_at = self.clock() if on else None
        self._pause.setText("Resume" if on else "Pause")
        if not on:
            self.refresh()

    def _tick(self) -> None:
        if self.isMinimized() or self._paused_at is not None:
            return
        self._show_last()
        if self.clock() - self._drawn_at >= CLOCK_REDRAW_S:
            self.refresh()

    def refresh(self) -> None:
        """Bring the open dashboard up to date with the log."""
        session = self.session
        if session is None:
            return
        started = time.perf_counter()
        # While paused, changed settings still redraw, from the log as it was.
        if self._paused_at is None:
            self.data.update(session.qsos(), session.contest, session.config)
            self._show_summary(session)
        now = self._now()
        board = self.board
        for panel in self._panels:
            panel.refresh(self.data, now, board.window, self.filters)
        self._drawn_at = self.clock()
        self._show_last()
        took_ms = (time.perf_counter() - started) * 1000
        self._soon.setInterval(max(REFRESH_MS, min(3000, round(took_ms * 4))))

    def _show_summary(self, session: LogSession) -> None:
        dim = style.TEXT_DIM
        items = session.contest.status_items(session.score())
        parts = [f"<b style='color:{style.TEXT}'>{session.contest.name}</b>"]
        parts.append(f"<b style='color:{style.ACCENT}'>{session.config.my_call}</b>")
        parts += [
            f"<span style='color:{dim}'>{label}</span> <b style='color:{style.TEXT}'>{value}</b>"
            for label, value in items
        ]
        self._summary.setText(f" <span style='color:{dim}'>·</span> ".join(parts))

    def _show_last(self) -> None:
        if not self.data.qsos:
            self._last.setText("")
            return
        qso, at = self.data.qsos[-1], self.data.times[-1]
        when = datetime.fromtimestamp(at, UTC).strftime("%H:%MZ")
        clock = self._paused_at if self._paused_at is not None else self.clock()
        if self.data.finished(clock):
            text = f"Finished log · last QSO {day_label(at)} {when}"
            tip = "“Last hour” and the like count back from this QSO, not from now."
        else:
            text, tip = f"Last: {qso.call} at {when}, {ago(clock - at)}", ""
        self._last.setToolTip(tip)
        self._last.setText(f"Paused · {text}" if self._paused_at is not None else text)

    # ------------------------------------------------------------------ #
    # dashboards
    # ------------------------------------------------------------------ #
    @property
    def board(self) -> Dashboard:
        return self.settings.dashboards[self.settings.current]

    def _fill_tabs(self) -> None:
        self._tabs.blockSignals(True)
        while self._tabs.count():
            self._tabs.removeTab(0)
        for board in self.settings.dashboards:
            self._tabs.addTab(board.name.replace("&", "&&"))
        self._tabs.setCurrentIndex(self.settings.current)
        self._tabs.blockSignals(False)
        self._show_board()

    def _tab_changed(self, index: int) -> None:
        if index >= 0:
            self.settings.current = index
            self._persist()
            self._show_board()

    def _tab_moved(self, start: int, end: int) -> None:
        boards = self.settings.dashboards
        boards.insert(end, boards.pop(start))
        self.settings.current = self._tabs.currentIndex()
        self._persist()

    def new_dashboard(self) -> None:
        self._ask_name("New Dashboard", "", lambda name: self._insert(Dashboard(name)))

    def duplicate_dashboard(self) -> None:
        self._insert(self.board.copy(name=f"{self.board.name} copy"))

    def rename_dashboard(self) -> None:
        def rename(name: str) -> None:
            self.board.name = name
            self._boards_changed()

        self._ask_name("Rename Dashboard", self.board.name, rename)

    def delete_dashboard(self) -> None:
        box = QMessageBox(
            QMessageBox.Icon.Question, "Delete Dashboard",
            f"Delete “{self.board.name}” and its {len(self.board.panels)} panels?\n"
            "Your log isn't affected.",
            QMessageBox.StandardButton.Cancel, self,
        )  # fmt: skip
        delete = box.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
        self._dialog = box
        box.finished.connect(lambda _r: box.clickedButton() is delete and self._delete_board())
        box.open()

    def _delete_board(self) -> None:
        del self.settings.dashboards[self.settings.current]
        if not self.settings.dashboards:
            self.settings.dashboards.append(Dashboard())
        self.settings.current = max(0, self.settings.current - 1)
        self._boards_changed()

    def add_starter(self, index: int) -> None:
        self._insert(starter_dashboards()[index])

    def restore_starters(self) -> None:
        """Add them after the user's own, which are left alone."""
        self.settings.current = len(self.settings.dashboards)
        self.settings.dashboards += starter_dashboards()
        self._boards_changed()

    def _insert(self, board: Dashboard) -> None:
        self.settings.current += 1
        self.settings.dashboards.insert(self.settings.current, board)
        self._boards_changed()

    def _boards_changed(self) -> None:
        self._persist()
        self._fill_tabs()

    def _ask_name(self, title: str, name: str, done: Callable[[str], None]) -> None:
        dialog = QInputDialog(self)
        dialog.setWindowTitle(title)
        dialog.setLabelText("Name:")
        dialog.setTextValue(name)
        dialog.textValueSelected.connect(lambda text: text.strip() and done(text.strip()))
        self._dialog = dialog
        dialog.open()

    # ------------------------------------------------------------------ #
    # panels
    # ------------------------------------------------------------------ #
    def _show_board(self) -> None:
        """Build the open dashboard's panels."""
        self._range.blockSignals(True)
        self._range.setCurrentIndex(self._range.findData(self.board.window))
        self._range.blockSignals(False)
        self._panels = []
        for spec in self.board.panels:
            panel = PanelView(spec, self._book)
            panel.on_changed = self._panel_changed
            panel.on_edit = self.edit_panel
            panel.on_duplicate = self._duplicate_panel
            panel.on_remove = self._remove_panel
            panel.on_step = self._step_panel
            panel.on_drag = self._drag_panel
            panel.on_filter = self._filter_to
            self._panels.append(panel)
        self._lay_out()
        if self.isVisible():
            self.refresh()

    def _lay_out(self) -> None:
        body = QWidget()
        grid = QGridLayout(body)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        for column in range(self._columns):
            grid.setColumnStretch(column, 1)
        places = pack([(p.spec.width, p.spec.height) for p in self._panels], self._columns)
        for panel, (row, column, height, width) in zip(self._panels, places, strict=True):
            grid.addWidget(panel, row, column, height, width)
        for row in range(max((r + h for r, _c, h, _w in places), default=0)):
            grid.setRowMinimumHeight(row, ROW_HEIGHT)
            grid.setRowStretch(row, 1)
        if not self._panels:
            empty = QLabel("This dashboard is empty. Add a panel to choose what it shows.")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(empty, 0, 0)
        # The old body goes, with any panels no longer shown — but later, since this
        # may be running from one of their menus.
        at = self._scroll.verticalScrollBar().value()
        old = self._scroll.takeWidget()
        self._scroll.setWidget(body)
        self._places = places
        if old is not None:
            old.deleteLater()
            QTimer.singleShot(0, lambda: self._scroll.verticalScrollBar().setValue(at))

    def _panel_changed(self, _panel: PanelView) -> None:
        self._persist()
        if self._places != pack(
            [(p.spec.width, p.spec.height) for p in self._panels], self._columns
        ):
            self._lay_out()
        self.refresh()

    def _panels_changed(self) -> None:
        self._persist()
        self._show_board()

    def add_panel(self) -> None:
        self._edit(PanelSpec(), new=True, done=self.board.panels.append)

    def edit_panel(self, panel: PanelView) -> None:
        board, at = self.board, self._panels.index(panel)
        self._edit(panel.spec, new=False, done=lambda spec: board.panels.__setitem__(at, spec))

    def _edit(self, spec: PanelSpec, *, new: bool, done: Callable[[PanelSpec], object]) -> None:
        editor = PanelEditor(
            spec, self.data, now=self._now, window=self.board.window, filters=self.filters,
            parent=self, new=new,
        )  # fmt: skip
        editor.setWindowModality(Qt.WindowModality.WindowModal)
        self._dialog = editor

        def finished(result: int) -> None:
            editor.stop()
            if result == QDialog.DialogCode.Accepted.value:
                done(editor.spec())
                self._panels_changed()

        editor.finished.connect(finished)
        editor.show()

    def _duplicate_panel(self, panel: PanelView) -> None:
        self.board.panels.insert(self._panels.index(panel) + 1, panel.spec.copy())
        self._panels_changed()

    def _remove_panel(self, panel: PanelView) -> None:
        del self.board.panels[self._panels.index(panel)]
        self._panels_changed()

    def _step_panel(self, panel: PanelView, step: int) -> None:
        at = self._panels.index(panel)
        self._move_panel(at, max(0, min(len(self._panels) - 1, at + step)))

    def _move_panel(self, start: int, end: int) -> None:
        if start != end:
            self.board.panels.insert(end, self.board.panels.pop(start))
            self._panels.insert(end, self._panels.pop(start))
            self._persist()
            self._lay_out()

    def _drag_panel(self, panel: PanelView, at: QPoint, dropped: bool) -> None:
        target = next(
            (p for p in self._panels if p.rect().contains(p.mapFromGlobal(at)) and p is not panel),
            None,
        )
        for other in self._panels:
            other.restyle(target=other is target and not dropped)
        if dropped and target is not None:
            start, end = self._panels.index(panel), self._panels.index(target)
            # Let the panel's own mouse event finish before its parent is replaced.
            QTimer.singleShot(0, lambda: self._move_panel(start, end))

    # ------------------------------------------------------------------ #
    # range and filters
    # ------------------------------------------------------------------ #
    def _range_changed(self) -> None:
        self.board.window = self._range.currentData()
        self._persist()
        self.refresh()

    def _build_filter_menu(self) -> None:
        self._filter_menu.clear()
        for dim in self.data.dimensions():
            if dim.id != TIME:
                self._filter_menu.addAction(dim.label + "…", lambda d=dim.id: self._pick_values(d))

    def _pick_values(self, dim_id: str) -> None:
        dialog = PickValuesDialog(
            f"Show only: {self.data.dimension(dim_id).label}",
            self.data.values(dim_id),
            self.filters.get(dim_id, []),
            self,
        )
        self._dialog = dialog

        def done(result: int) -> None:
            if result == QDialog.DialogCode.Accepted.value:
                self.set_filter(dim_id, dialog.chosen())

        dialog.finished.connect(done)
        dialog.open()

    def set_filter(self, dim_id: str, values: list) -> None:
        """Count only QSOs with one of ``values``; [] lifts the filter."""
        self.set_filters({dim_id: values})

    def set_filters(self, changes: dict[str, list]) -> None:
        for dim_id, values in changes.items():
            if values:
                self.filters[dim_id] = list(values)
            else:
                self.filters.pop(dim_id, None)
        self._fill_chips()
        self.refresh()

    def _filter_to(self, picked: dict[str, object]) -> None:
        """A mark was clicked: show only that, or lift its filters if all of them were
        already on."""
        again = all(self.filters.get(dim_id) == [value] for dim_id, value in picked.items())
        changes = {dim_id: [] if again else [value] for dim_id, value in picked.items()}
        # Not from inside the chart's own mouse event.
        QTimer.singleShot(0, lambda: self.set_filters(changes))

    def _fill_chips(self) -> None:
        while (item := self._chips.takeAt(0)) is not None:
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        for dim_id, values in self.filters.items():
            text = f"{self.data.dimension(dim_id).label}: "
            text += describe_filters({dim_id: values}, self.data)
            chip = QPushButton(f"{text}  ✕")
            chip.setToolTip("Remove this filter")
            chip.setStyleSheet(
                f"QPushButton {{ background: {style.tint(style.ACCENT, 0.2)}; color: {style.TEXT};"
                f" border: 1px solid {style.ACCENT}; border-radius: 5px; padding: 5px 10px;"
                f" font-weight: 400; }}"
            )
            chip.clicked.connect(lambda _c=False, d=dim_id: self.set_filter(d, []))
            self._chips.addWidget(chip)
