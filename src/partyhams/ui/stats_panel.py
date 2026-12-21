"""One panel of the Statistics window: a header, and its chart or table."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QActionGroup, QColor, QFont, QFontMetrics, QGuiApplication, QMouseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QSizePolicy,
    QStackedLayout,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from partyhams.stats.compute import OTHER, Result, compute, previous_totals, to_csv_rows
from partyhams.stats.data import HOUR, TIME, Dataset
from partyhams.stats.maps import area_name, chosen_area, compute_map, place_details
from partyhams.stats.views import (
    CHARTS,
    GRID_COLUMNS,
    MAX_HEIGHT,
    MEASURES,
    SHOW_AS,
    SPLIT_MEASURES,
    WINDOWS,
    PanelSpec,
)
from partyhams.ui import style
from partyhams.ui.stats_charts import ChartView, ColorBook
from partyhams.ui.stats_map import MapPanel

_WIDTHS = {1: "Quarter", 2: "Half", 3: "Three quarters", 4: "Full width"}
_HEIGHTS = {1: "Short", 2: "Medium", 3: "Tall", 4: "Extra tall"}


def lower_first(text: str) -> str:
    """``Operator`` -> ``operator``, but ``QSOs`` and ``CQ zone`` as they are."""
    return text if text[:2].isupper() else text[:1].lower() + text[1:]


def describe(spec: PanelSpec, data: Dataset) -> str:
    """A title for a panel the user didn't name: "QSOs per hour by operator and mode"."""

    def name(dim_id: str) -> str:
        return lower_first(data.dimension(dim_id).label.removesuffix(" (UTC)"))

    if spec.split == SPLIT_MEASURES:
        what = ", ".join(MEASURES[m].short for m in spec.columns[:4])
        what += "…" if len(spec.columns) > 4 else ""
    else:
        what = MEASURES[spec.measure].label
        if spec.show_as != "value":
            what += f" ({lower_first(SHOW_AS[spec.show_as])})"
    if spec.chart == "map":
        if spec.map_view == "world":
            return f"{what} around the world"
        return f"{what} in {area_name(spec.map_view, chosen_area(data, spec))}"
    groups = [name(d) for d in (spec.group, spec.split) if d and d != SPLIT_MEASURES]
    return what + (f" by {' and '.join(groups)}" if groups else "")


def describe_filters(filters: dict[str, list], data: Dataset) -> str:
    parts = []
    for dim_id, values in filters.items():
        if values:
            names = [data.label(dim_id, v) for v in values]
            shown = ", ".join(names[:3]) + (f" +{len(names) - 3}" if len(names) > 3 else "")
            parts.append(shown)
    return " · ".join(parts)


class StatsTable(QTableWidget):
    """The table form of a panel. Click a heading to sort; the choice is kept."""

    def __init__(self) -> None:
        super().__init__()
        self.on_sort: Callable[[str, str], None] | None = None  # (sort, column key)
        self.on_pick: Callable[[object, object], None] | None = None
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setShowGrid(False)
        self.verticalHeader().hide()
        header = self.horizontalHeader()
        header.setSectionsClickable(True)
        header.setHighlightSections(False)
        header.sectionClicked.connect(self._heading_clicked)
        self.cellClicked.connect(self._cell_clicked)
        self._spec, self._result = PanelSpec(), Result()
        self._shown: tuple = ()

    def restyle(self) -> None:
        """Rows tall enough for the app's font size."""
        font = QFont(self.font())
        font.setPixelSize(style.active_font()[1])
        self.verticalHeader().setDefaultSectionSize(QFontMetrics(font).height() + 10)

    def set_data(self, spec: PanelSpec, result: Result) -> None:
        self._spec, self._result = spec, result
        keys = [str(c.key) for c in result.columns] if result.split else []
        head = [result.group_label or "Everything"]
        head += [c.label for c in result.columns] if result.split else []
        if not result.several:
            head.append("Total" if result.split else result.measure.short)
            keys.append("")
        self._keys = keys
        rows = []
        for row in result.rows:
            cells = [row.long + (" (partial)" if row.partial else "")]
            if result.split:
                cells += [
                    result.format(v, c) for v, c in zip(row.values, result.columns, strict=True)
                ]
            if not result.several:
                cells.append(result.format(row.total))
            rows.append(cells)
        if len(result.rows) > 1:
            cells = ["All" if result.matched == len(result.rows) else f"All {result.matched}"]
            if result.split:
                cells += [
                    result.format(v, c) for v, c in zip(result.totals, result.columns, strict=True)
                ]
            if not result.several:
                cells.append(result.format(result.total))
            rows.append(cells)
        shown = (
            tuple(head),
            tuple(map(tuple, rows)),
            style.active_name(),
            spec.sort,
            spec.sort_column,
        )
        if shown == self._shown:
            return
        self._shown = shown
        self._fill(head, rows)

    def _fill(self, head: list[str], rows: list[list[str]]) -> None:
        self.setUpdatesEnabled(False)
        self.setColumnCount(len(head))
        self.setRowCount(len(rows))
        self.setHorizontalHeaderLabels(head)
        for i in range(len(head)):
            align = Qt.AlignmentFlag.AlignLeft if i == 0 else Qt.AlignmentFlag.AlignRight
            self.horizontalHeaderItem(i).setTextAlignment(align | Qt.AlignmentFlag.AlignVCenter)
        bold = QFont(self.font())
        bold.setBold(True)
        has_footer = len(rows) > 1
        for n, cells in enumerate(rows):
            footer = has_footer and n == len(rows) - 1
            for i, text in enumerate(cells):
                item = self.item(n, i)
                if item is None:
                    item = QTableWidgetItem()
                    self.setItem(n, i, item)
                item.setText(text)
                align = Qt.AlignmentFlag.AlignLeft if i == 0 else Qt.AlignmentFlag.AlignRight
                item.setTextAlignment(align | Qt.AlignmentFlag.AlignVCenter)
                item.setFont(bold if footer else self.font())
                zero = i > 0 and text in ("0", "0.0", "0%", "–")
                item.setForeground(QColor(style.TEXT_DIM if zero else style.TEXT))
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setMinimumSectionSize(48)
        at = self._sorted_section()
        if at is not None:  # Qt's own arrow is drawn over right-aligned text
            down = self._spec.sort in ("auto", "value", "name_desc")
            self.horizontalHeaderItem(at).setText(f"{head[at]} {'▾' if down else '▴'}")
        self.setUpdatesEnabled(True)

    def _sorted_section(self) -> int | None:
        spec = self._spec
        if spec.sort in ("name", "name_desc"):
            return 0
        if self._result.ordered and spec.sort == "auto":
            return None
        wanted = spec.sort_column
        if self._result.several and not wanted:
            wanted = self._keys[0] if self._keys else ""
        if wanted not in self._keys:
            wanted = ""
        return self._keys.index(wanted) + 1 if wanted in self._keys else None

    def _heading_clicked(self, section: int) -> None:
        if self.on_sort is None or section > len(self._keys):
            return
        same = section == self._sorted_section()
        if section == 0:
            self.on_sort("name_desc" if same and self._spec.sort == "name" else "name", "")
            return
        falling = same and self._spec.sort in ("auto", "value")
        self.on_sort("value_asc" if falling else "value", self._keys[section - 1])

    def _cell_clicked(self, row: int, section: int) -> None:
        if self.on_pick is None or row >= len(self._result.rows):
            return
        group = self._result.rows[row].key if self._spec.group not in (TIME, HOUR) else None
        split = None
        if 0 < section <= len(self._result.columns) and self._result.split:
            key = self._result.columns[section - 1].key
            if self._spec.split not in (SPLIT_MEASURES, TIME, HOUR) and key != OTHER:
                split = key
        if group is not None or split is not None:
            self.on_pick(group, split)


class PanelView(QFrame):
    """A panel in the grid. Drag its title to move it; everything else is in its menu."""

    def __init__(self, spec: PanelSpec, book: ColorBook, *, editable: bool = True) -> None:
        super().__init__()
        self.spec = spec
        self._book = book
        self._result = Result()
        #: Called with the panel when its spec changed and should be redrawn and saved…
        self.on_changed: Callable[[PanelView], None] | None = None
        #: …when it should be edited, copied, removed, or moved (by steps, or to a point).
        self.on_edit: Callable[[PanelView], None] | None = None
        self.on_duplicate: Callable[[PanelView], None] | None = None
        self.on_remove: Callable[[PanelView], None] | None = None
        self.on_step: Callable[[PanelView, int], None] | None = None
        self.on_drag: Callable[[PanelView, QPoint, bool], None] | None = None  # …, dropped
        self.on_filter: Callable[[dict[str, object]], None] | None = None  # dimension: value
        self._drag_from: QPoint | None = None
        self._dragging = False

        self.setObjectName("statsPanel")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        # The dashboard decides the width: a wide child, even one not showing (the map's
        # controls), mustn't push the panels off the edge of the window.
        self.setMinimumWidth(100)
        self._title = QLabel()
        self._title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._note = QLabel()
        self._menu_btn = QToolButton()
        self._menu_btn.setText("⋯")
        self._menu_btn.setToolTip("Edit, resize, copy or remove this panel")
        self._menu_btn.setAccessibleName("Panel menu")
        self._menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._menu = QMenu(self)
        self._menu.aboutToShow.connect(self._build_menu)
        self._menu_btn.setMenu(self._menu)
        self._menu_btn.setVisible(editable)
        header = QHBoxLayout()
        header.setContentsMargins(10, 6, 6, 2)
        header.addWidget(self._title, 1)
        header.addWidget(self._note)
        header.addWidget(self._menu_btn)

        self.chart = ChartView()
        self.table = StatsTable()
        self.chart.on_pick = self.table.on_pick = self._picked
        self.table.on_sort = self._sort_by
        self.map = MapPanel(book, selectable=editable)
        self.map.on_filter = lambda dim, key: self.on_filter and self.on_filter({dim: key})
        self.map.on_choose = lambda view, area: self._set(map_view=view, map_area=area)
        body = QWidget()
        self._stack = QStackedLayout(body)
        self._stack.addWidget(self.chart)
        self._stack.addWidget(self.table)
        self._stack.addWidget(self.map)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        layout.addLayout(header)
        layout.addWidget(body, 1)
        self.restyle()

    # ------------------------------------------------------------------ #
    def restyle(self, target: bool = False) -> None:
        """Colours from the theme. ``target`` marks where a dragged panel would land."""
        edge = style.ACCENT if target else style.BORDER
        self.setStyleSheet(
            f"QFrame#statsPanel {{ background: {style.BG_PANEL}; border: 1px solid {edge};"
            f" border-radius: 6px; }}"
            f"QToolButton {{ background: transparent; color: {style.TEXT_DIM}; border: none;"
            f" border-radius: 4px; padding: 0 6px; font-size: 16px; }}"
            f"QToolButton:hover {{ background: {style.BORDER}; color: {style.TEXT}; }}"
            f"QToolButton::menu-indicator {{ image: none; }}"
            f"QTableWidget {{ border: none; }}"
        )
        self._title.setStyleSheet(f"color: {style.TEXT}; font-weight: 600;")
        self._note.setStyleSheet(f"color: {style.TEXT_DIM};")
        self.table.restyle()
        self.map.restyle()

    def refresh(self, data: Dataset, now: float, window: str, filters: dict[str, list]) -> Result:
        spec = self.spec
        title = spec.title or describe(spec, data)
        self._title.setText(title)
        self._title.setToolTip(title)
        note = []
        if spec.window and spec.window != window:
            own_range = WINDOWS[spec.window][0]
            if own_range.lower() not in title.lower():
                note.append(own_range)
        if any(spec.filters.values()):
            note.append(describe_filters(spec.filters, data))
        self._note.setText(" · ".join(note))
        if spec.chart == "map":
            found = compute_map(data, spec, now=now, window=window, filters=filters)
            self._result = found.areas
            self.map.ask = lambda dim, key: place_details(
                data, spec, dim, key, now=now, window=window, filters=filters
            )
            self.map.is_filtered = lambda dim, key: filters.get(dim) == [key]
            self.map.set_data(spec, found, data)
            self._stack.setCurrentWidget(self.map)
            return self._result
        result = self._result = compute(data, spec, now=now, window=window, filters=filters)
        if spec.chart == "table" and not result.message:
            self.table.set_data(spec, result)
            self._stack.setCurrentWidget(self.table)
            return result
        previous = {}
        if spec.chart == "number":
            previous = previous_totals(data, spec, now=now, window=window, filters=filters)
        self.chart.set_data(spec, result, self._book, previous)
        self._stack.setCurrentWidget(self.chart)
        return result

    # ------------------------------------------------------------------ #
    # menu
    # ------------------------------------------------------------------ #
    def _build_menu(self) -> None:
        menu = self._menu
        menu.clear()
        menu.addAction("Edit…", lambda: self.on_edit and self.on_edit(self))
        self._choices(menu.addMenu("Show as"), "chart", self._charts())
        ranges = {"": "Same as the dashboard", **{k: v[0] for k, v in WINDOWS.items()}}
        self._choices(menu.addMenu("Time range"), "window", ranges)
        menu.addSeparator()
        self._choices(menu.addMenu("Width"), "width",
                      {n: _WIDTHS[n] for n in range(1, GRID_COLUMNS + 1)})  # fmt: skip
        self._choices(menu.addMenu("Height"), "height",
                      {n: _HEIGHTS[n] for n in range(1, MAX_HEIGHT + 1)})  # fmt: skip
        menu.addAction("Move Earlier", lambda: self.on_step and self.on_step(self, -1))
        menu.addAction("Move Later", lambda: self.on_step and self.on_step(self, 1))
        menu.addSeparator()
        menu.addAction("Copy as Table", self.copy_table)
        menu.addAction("Copy as Picture", self.copy_picture)
        menu.addAction("Save as CSV…", self._save_csv)
        menu.addSeparator()
        menu.addAction("Duplicate", lambda: self.on_duplicate and self.on_duplicate(self))
        menu.addAction("Remove", lambda: self.on_remove and self.on_remove(self))

    def _charts(self) -> dict[str, str]:
        if self.spec.split == SPLIT_MEASURES:
            return {"table": CHARTS["table"]}
        return CHARTS

    def _choices(self, menu: QMenu, name: str, options: dict) -> None:
        group = QActionGroup(menu)
        for value, label in options.items():
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(getattr(self.spec, name) == value)
            group.addAction(action)
            action.triggered.connect(lambda _c=False, v=value: self._set(**{name: v}))

    def _set(self, **changes) -> None:
        for name, value in changes.items():
            setattr(self.spec, name, value)
        if self.on_changed is not None:
            self.on_changed(self)

    def _sort_by(self, sort: str, column: str) -> None:
        self._set(sort=sort, sort_column=column)

    def _picked(self, row, col) -> None:
        """A click on a mark filters the dashboard to it: its row, and the split part if
        one was hit."""
        if self.on_filter is None:
            return
        picked = {}
        if col is not None and self.spec.split not in ("", SPLIT_MEASURES, TIME, HOUR):
            picked[self.spec.split] = col
        if row is not None and self.spec.group not in ("", TIME, HOUR):
            picked[self.spec.group] = row
        if picked:
            self.on_filter(picked)

    # --- taking the numbers elsewhere --------------------------------------- #
    def csv_text(self, delimiter: str = ",") -> str:
        out = io.StringIO()
        writer = csv.writer(out, delimiter=delimiter, lineterminator="\n")
        writer.writerows(to_csv_rows(self._result))
        return out.getvalue()

    def copy_table(self) -> None:
        QGuiApplication.clipboard().setText(self.csv_text("\t"))  # tabs paste into cells

    def copy_picture(self) -> None:
        QGuiApplication.clipboard().setPixmap(self.grab())

    def _save_csv(self) -> None:
        name = "".join(c if c.isalnum() else "-" for c in self._title.text()).strip("-").lower()
        dialog = QFileDialog(self.window(), "Save as CSV", f"{name or 'statistics'}.csv")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter("CSV (*.csv)")
        dialog.setDefaultSuffix("csv")
        text = self.csv_text()  # what was on screen, not what is once they've typed a name

        def save(path: str) -> None:
            try:
                Path(path).write_text(text, encoding="utf-8")
            except OSError as exc:
                self._note.setText(f"Couldn't save: {exc.strerror}")

        dialog.fileSelected.connect(save)
        dialog.open()

    # ------------------------------------------------------------------ #
    # dragging by the header
    # ------------------------------------------------------------------ #
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        in_header = event.position().y() <= self._title.geometry().bottom() + 4
        if event.button() == Qt.MouseButton.LeftButton and in_header:
            self._drag_from = event.position().toPoint()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        if self._drag_from is None or self.on_drag is None:
            return
        moved = (event.position().toPoint() - self._drag_from).manhattanLength()
        if self._dragging or moved > 8:
            self._dragging = True
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.on_drag(self, event.globalPosition().toPoint(), False)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        dragging, self._dragging, self._drag_from = self._dragging, False, None
        self.unsetCursor()
        if dragging and self.on_drag is not None:
            self.on_drag(self, event.globalPosition().toPoint(), True)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        if self.on_edit is not None and self._title.geometry().contains(event.position().toPoint()):
            self.on_edit(self)
