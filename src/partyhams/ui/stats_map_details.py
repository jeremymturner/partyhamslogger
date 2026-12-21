"""The strip along the bottom of a map: one place's QSOs, by mode and by operator."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

from partyhams.stats.geo import name_of
from partyhams.stats.maps import PlaceDetails
from partyhams.ui import style
from partyhams.ui.stats_charts import ChartView, ColorBook


class MapDetails(QWidget):
    def __init__(self, book: ColorBook) -> None:
        super().__init__()
        self._book = book
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        #: Set by the map panel.
        self.on_close: Callable[[], None] | None = None
        self.on_filter: Callable[[], None] | None = None
        self.title = QLabel()
        self.filter_btn = QPushButton()
        self.filter_btn.clicked.connect(lambda: self.on_filter and self.on_filter())
        close = QToolButton()
        close.setText("✕")
        close.setToolTip("Close (or click the place again)")
        close.setAccessibleName("Close details")
        close.clicked.connect(lambda: self.on_close and self.on_close())
        top = QHBoxLayout()
        top.addWidget(self.title, 1)
        top.addWidget(self.filter_btn)
        top.addWidget(close)

        self.by_mode, self.by_operator = ChartView(), ChartView()
        self._captions = [QLabel("By mode"), QLabel("By operator")]
        charts = QHBoxLayout()
        charts.setSpacing(12)
        for caption, chart, share in (
            (self._captions[0], self.by_mode, 2),
            (self._captions[1], self.by_operator, 3),
        ):
            column = QVBoxLayout()
            column.setSpacing(0)
            column.addWidget(caption)
            column.addWidget(chart, 1)
            charts.addLayout(column, share)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 8, 4)
        layout.setSpacing(2)
        layout.addLayout(top)
        layout.addLayout(charts, 1)
        self.restyle()

    def restyle(self) -> None:
        self.setObjectName("mapDetails")
        self.setStyleSheet(
            f"QWidget#mapDetails {{ background: {style.BG_PANEL};"
            f" border-top: 1px solid {style.BORDER}; }}"
            f"QPushButton {{ background: {style.BG_INPUT}; color: {style.TEXT};"
            f" border: 1px solid {style.BORDER}; border-radius: 5px; padding: 3px 10px; }}"
            f"QPushButton:hover {{ border-color: {style.ACCENT}; }}"
        )
        self.title.setStyleSheet(f"color: {style.TEXT}; font-weight: 600;")
        for caption in self._captions:
            caption.setStyleSheet(f"color: {style.TEXT_DIM};")

    def set_data(self, details: PlaceDetails, filtered: bool) -> None:
        plural = "" if details.count == 1 else "s"
        self.title.setText(f"{name_of(details.key)}: {details.count:,} QSO{plural}")
        self.filter_btn.setText("Remove Filter" if filtered else "Filter Dashboard to This")
        self.filter_btn.setEnabled(filtered or details.count > 0)
        self.by_mode.set_data(details.mode_spec, details.by_mode, self._book)
        self.by_operator.set_data(details.operator_spec, details.by_operator, self._book)
