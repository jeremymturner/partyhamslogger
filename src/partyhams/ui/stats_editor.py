"""The panel editor (with a live preview) and the pick-some-values dialog."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from partyhams.stats.compute import problem
from partyhams.stats.data import DAY, HOUR, TIME, Dataset
from partyhams.stats.maps import map_problem
from partyhams.stats.views import (
    BUCKETS,
    CHARTS,
    MAP_VIEWS,
    MAX_LIMIT,
    MEASURES,
    SHOW_AS,
    SORTS,
    SPLIT_MEASURES,
    WINDOWS,
    PanelSpec,
)
from partyhams.ui import style
from partyhams.ui.stats_charts import ColorBook
from partyhams.ui.stats_map import area_items, fill_areas
from partyhams.ui.stats_panel import PanelView, describe, describe_filters

MAX_FILTERS = 3


class PickValuesDialog(QDialog):
    """Tick the operators / bands / sections… to keep. None ticked means all."""

    def __init__(
        self, title: str, values: list[tuple[object, str, int]], chosen: list,
        parent: QWidget | None = None,
    ) -> None:  # fmt: skip
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(320, 420)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search")
        self._search.setClearButtonEnabled(True)
        self._list = QListWidget()
        self._list.setStyleSheet(
            f"QListWidget {{ background: {style.BG_INPUT}; border: 1px solid {style.BORDER};"
            f" border-radius: 5px; }}"
        )
        known = {key for key, _label, _count in values}
        # Something chosen earlier but not in this log yet must stay choosable.
        rows = [*values, *((v, str(v) or "(none)", 0) for v in chosen if v not in known)]
        for key, label, count in rows:
            item = QListWidgetItem(f"{label}   ({count:,})")
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            on = key in chosen
            item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
            self._list.addItem(item)
        clear = QPushButton("Clear")
        clear.clicked.connect(self._clear)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.addButton(clear, QDialogButtonBox.ButtonRole.ResetRole)
        layout = QVBoxLayout(self)
        layout.addWidget(self._search)
        layout.addWidget(self._list, 1)
        layout.addWidget(buttons)
        self._search.textChanged.connect(self._filter)

    def _items(self) -> list[QListWidgetItem]:
        return [self._list.item(i) for i in range(self._list.count())]

    def _filter(self, text: str) -> None:
        for item in self._items():
            item.setHidden(text.strip().upper() not in item.text().upper())

    def _clear(self) -> None:
        for item in self._items():
            item.setCheckState(Qt.CheckState.Unchecked)

    def chosen(self) -> list:
        return [
            item.data(Qt.ItemDataRole.UserRole)
            for item in self._items()
            if item.checkState() == Qt.CheckState.Checked
        ]


class _FilterRow(QWidget):
    """ "Only: [Band] [20m, 40m]"."""

    def __init__(self, data: Dataset, on_change: Callable[[], None]) -> None:
        super().__init__()
        self._data, self._on_change = data, on_change
        self.values: list = []
        self._dialog: PickValuesDialog | None = None
        self.dim = QComboBox()
        self.dim.addItem("Everything", "")
        for d in data.dimensions():
            if d.id != TIME:
                self.dim.addItem(d.label, d.id)
        self._pick = QPushButton("Choose…")
        self._pick.clicked.connect(self._choose)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.dim, 1)
        row.addWidget(self._pick, 1)
        self.dim.currentIndexChanged.connect(self._dim_changed)
        self._show()

    def set(self, dim_id: str, values: list) -> None:
        if self.dim.findData(dim_id) < 0:  # another contest's field: keep it
            self.dim.addItem(self._data.dimension(dim_id).label, dim_id)
        self.dim.blockSignals(True)
        self.dim.setCurrentIndex(self.dim.findData(dim_id))
        self.dim.blockSignals(False)
        self.values = list(values)
        self._show()

    def _dim_changed(self) -> None:
        self.values = []
        self._show()
        self._on_change()

    def _show(self) -> None:
        dim_id = self.dim.currentData()
        self._pick.setVisible(bool(dim_id))
        text = describe_filters({dim_id: self.values}, self._data) if dim_id else ""
        self._pick.setText(text or "Choose…")

    def _choose(self) -> None:
        dim_id = self.dim.currentData()
        dialog = PickValuesDialog(
            self.dim.currentText(),
            self._data.values(dim_id) if self._data.has_dimension(dim_id) else [],
            self.values,
            self,
        )
        self._dialog = dialog  # keep alive while open

        def done(result: int) -> None:
            if result == QDialog.DialogCode.Accepted.value:
                self.values = dialog.chosen()
                self._show()
                self._on_change()

        dialog.finished.connect(done)
        dialog.open()


class PanelEditor(QDialog):
    """Build a panel by saying what to show; the preview follows along, live."""

    def __init__(
        self, spec: PanelSpec, data: Dataset, *, now: Callable[[], float], window: str,
        filters: dict[str, list], parent: QWidget | None = None, new: bool = False,
    ) -> None:  # fmt: skip
        super().__init__(parent)
        self.setWindowTitle("New Panel" if new else "Edit Panel")
        self.resize(920, 580)
        self._data, self._now, self._window, self._filters = data, now, window, filters
        self._base = spec.copy()
        self._loading = True

        self._title = QLineEdit(spec.title)
        self._chart = _combo(CHARTS, spec.chart)
        self._measure = _combo({k: m.label for k, m in MEASURES.items()}, spec.measure)
        dims = {d.id: d.label for d in data.dimensions()}
        for used in (spec.group, spec.split):
            if used and used != SPLIT_MEASURES:
                dims.setdefault(used, data.dimension(used).label)
        self._group = _combo({"": "Nothing (one total)", **dims}, spec.group)
        self._split = _combo(
            {"": "Nothing", **dims, SPLIT_MEASURES: "Several measures side by side"}, spec.split
        )
        self._columns = QListWidget()
        self._columns.setFixedHeight(130)
        ordered = [*spec.columns, *(m for m in MEASURES if m not in spec.columns)]
        for measure_id in ordered:
            item = QListWidgetItem(MEASURES[measure_id].label)
            item.setData(Qt.ItemDataRole.UserRole, measure_id)
            item.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsUserCheckable
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsDragEnabled
            )
            on = measure_id in spec.columns
            item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
            self._columns.addItem(item)
        self._columns.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self._columns.setToolTip("Tick the columns you want; drag them into order")
        self._map_view = _combo(MAP_VIEWS, spec.map_view)
        self._map_area = QComboBox()
        self._fill_map_areas(spec.map_area)
        self._stacked = QCheckBox("Stack the parts into one bar")
        self._stacked.setChecked(spec.stacked)
        self._show_as = _combo(SHOW_AS, spec.show_as)
        self._range = _combo(
            {"": "Same as the dashboard", **{k: v[0] for k, v in WINDOWS.items()}}, spec.window
        )
        self._bucket = _combo(BUCKETS, spec.bucket)
        self._sort = _combo(SORTS, spec.sort)
        self._limit = QSpinBox()
        self._limit.setRange(0, MAX_LIMIT)
        self._limit.setSpecialValueText("All")
        self._limit.setValue(spec.limit)
        self._rows = [_FilterRow(data, self._changed) for _ in range(MAX_FILTERS)]
        used = [(k, v) for k, v in spec.filters.items() if v]
        for row, (dim_id, values) in zip(self._rows, used, strict=False):
            row.set(dim_id, values)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.addRow("Show", self._measure)
        form.addRow("Grouped by", self._group)
        form.addRow("Split by", self._split)
        form.addRow("Columns", self._columns)
        form.addRow("Drawn as", self._chart)
        form.addRow("Map of", self._map_view)
        form.addRow("", self._map_area)
        form.addRow("", self._stacked)
        form.addRow("Values as", self._show_as)
        form.addRow("Time range", self._range)
        form.addRow("Time step", self._bucket)
        form.addRow("Order", self._sort)
        form.addRow("At most", self._limit)
        for n, row in enumerate(self._rows):
            form.addRow("Only" if n == 0 else "and", row)
        form.addRow("Title", self._title)
        self._form = form

        self._preview = PanelView(self.spec(), ColorBook(), editable=False)
        self._hint = QLabel()
        self._hint.setWordWrap(True)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self._ok.setText("Add Panel" if new else "Save")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        left = QWidget()
        left.setLayout(form)
        left.setFixedWidth(360)
        right = QVBoxLayout()
        right.addWidget(self._preview, 1)
        right.addWidget(self._hint)
        top = QHBoxLayout()
        top.addWidget(left)
        top.addLayout(right, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(top, 1)
        layout.addWidget(buttons)

        for combo in (
            self._chart, self._measure, self._group, self._split, self._show_as,
            self._range, self._bucket, self._sort, self._map_area,
        ):  # fmt: skip
            combo.currentIndexChanged.connect(self._changed)
        self._split.currentIndexChanged.connect(self._split_changed)
        self._map_view.currentIndexChanged.connect(self._map_view_changed)
        self._stacked.toggled.connect(self._changed)
        self._limit.valueChanged.connect(self._changed)
        self._title.textChanged.connect(self._changed)
        self._columns.itemChanged.connect(self._changed)
        self._columns.model().rowsMoved.connect(self._changed)
        self._timer = QTimer(self)  # the preview is as live as the panel will be
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()
        self._loading = False
        self._changed()

    def stop(self) -> None:
        self._timer.stop()

    def spec(self) -> PanelSpec:
        columns = [
            item.data(Qt.ItemDataRole.UserRole)
            for item in (self._columns.item(i) for i in range(self._columns.count()))
            if item is not None and item.checkState() == Qt.CheckState.Checked
        ]
        filters = {r.dim.currentData(): r.values for r in self._rows if r.values}
        same_split = self._split.currentData() == self._base.split
        return self._base.copy(
            title=self._title.text().strip(),
            chart=self._chart.currentData(),
            measure=self._measure.currentData(),
            group=self._group.currentData(),
            split=self._split.currentData(),
            columns=columns or ["qsos"],
            stacked=self._stacked.isChecked(),
            show_as=self._show_as.currentData(),
            window=self._range.currentData(),
            bucket=self._bucket.currentData(),
            sort=self._sort.currentData(),
            sort_column=self._base.sort_column if same_split else "",
            limit=self._limit.value(),
            filters=filters,
            map_view=self._map_view.currentData(),
            map_area=self._map_area.currentData() or "",
        )

    def _fill_map_areas(self, area: str) -> None:
        fill_areas(self._map_area, area_items(self._data, self._map_view.currentData()))
        self._map_area.setCurrentIndex(max(0, self._map_area.findData(area)))

    def _map_view_changed(self) -> None:
        self._map_area.blockSignals(True)
        self._fill_map_areas("")
        self._map_area.blockSignals(False)
        self._changed()

    def _split_changed(self) -> None:
        if self._split.currentData() == SPLIT_MEASURES:
            self._chart.setCurrentIndex(self._chart.findData("table"))
        elif self._split.currentData() in (TIME, HOUR) and self._chart.currentData() in (
            "bars", "line",
        ):  # fmt: skip
            self._chart.setCurrentIndex(self._chart.findData("heatmap"))

    def _changed(self, *_args) -> None:
        if self._loading:
            return
        spec = self.spec()
        several = spec.split == SPLIT_MEASURES
        self._form.setRowVisible(self._columns, several)
        self._form.setRowVisible(self._measure, not several)
        self._form.setRowVisible(self._show_as, not several)
        self._form.setRowVisible(self._stacked, spec.chart == "bars" and bool(spec.split))
        self._form.setRowVisible(
            self._bucket, TIME in (spec.group, spec.split) and spec.chart != "map"
        )
        is_map = spec.chart == "map"
        self._form.setRowVisible(self._map_view, is_map)
        self._form.setRowVisible(self._map_area, is_map and spec.map_view != "world")
        self._form.setRowVisible(self._group, not is_map)
        in_order = spec.group in (TIME, HOUR, DAY)
        self._form.setRowVisible(self._limit, bool(spec.group) and not in_order and not is_map)
        self._form.setRowVisible(self._sort, bool(spec.group) and spec.group != TIME and not is_map)
        for before, row in zip(self._rows, self._rows[1:], strict=False):
            # One spare row at a time.
            used = bool(before.dim.currentData() or row.dim.currentData())
            self._form.setRowVisible(row, used)
        self._title.setPlaceholderText(describe(spec, self._data))
        self._preview.spec = spec
        self._refresh()

    def _refresh(self) -> None:
        spec = self._preview.spec
        self._preview.refresh(self._data, self._now(), self._window, self._filters)
        self._hint.setText(_advice(spec))
        # Fine to save a panel for another contest, but not one that never works.
        check = map_problem if spec.chart == "map" else problem
        self._ok.setEnabled(not check(self._data, spec) or spec == self._base)


def _advice(spec: PanelSpec) -> str:
    """A line about choices that don't do what one might expect."""
    measure = MEASURES[spec.measure]
    if spec.chart == "map":
        return "Point at a place for its numbers, divided up by what you split by."
    if spec.split != SPLIT_MEASURES:
        if spec.show_as in ("percent", "share") and not measure.additive:
            return f"{measure.label} can't be a percentage, so the values are shown."
        if spec.show_as == "running" and (not measure.additive or spec.group not in (TIME, DAY)):
            return "A running total needs a count, grouped by time or day; showing the values."
        if spec.chart == "line" and spec.group not in (TIME, HOUR, DAY):
            return "Lines need time, hour or day to run along, so bars are shown."
    if spec.split == SPLIT_MEASURES or measure.id in ("rate", "points_rate", "hours"):
        if spec.group == TIME and spec.split != SPLIT_MEASURES:
            return "Per hour, over each time step."
        return "Per hour on the air: breaks of more than 30 minutes aren't counted."
    return ""


def _combo(options: dict, current) -> QComboBox:
    combo = QComboBox()
    for value, label in options.items():
        combo.addItem(label, value)
    combo.setCurrentIndex(max(0, combo.findData(current)))
    return combo
