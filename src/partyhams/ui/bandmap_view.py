"""The bandmap display: a vertical frequency scale with a clickable call per spot.

Lowest frequency at the top, as in N1MM. The view follows the radio; the wheel pans,
Ctrl+wheel (or the window's +/- buttons) zooms. Colors come from the live theme.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from html import escape

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QMouseEvent, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import QMenu, QToolTip, QWidget

from partyhams.cluster.bandmap import BandmapEntry, layout_labels
from partyhams.core.models import Band
from partyhams.ui import style

#: How a spot is colored: already worked, a new multiplier, or simply workable.
WORKED, MULT, NEW = "worked", "mult", "new"

MIN_SPAN_HZ = 2_000
DEFAULT_SPAN_HZ = 25_000
_ZOOM = 1.5
_TICKS_HZ = (100, 500, 1_000, 5_000, 10_000, 25_000, 50_000, 100_000, 500_000, 1_000_000)


class BandmapView(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        #: on_work(entry, load): a spot was clicked (load=False) or double-clicked.
        self.on_work: Callable[[BandmapEntry, bool], None] | None = None
        #: on_tune(freq_hz): the frequency scale was clicked.
        self.on_tune: Callable[[int], None] | None = None
        self.on_remove: Callable[[BandmapEntry], None] | None = None
        #: on_block(entry, spotter): never show this call, or this spotter's spots.
        self.on_block: Callable[[BandmapEntry, bool], None] | None = None
        self._band: Band | None = None
        self._entries: list[tuple[BandmapEntry, str]] = []  # (entry, status), by frequency
        self._dial: int | None = None
        self._tolerance = 0
        self._center = 0.0
        self._span = float(DEFAULT_SPAN_HZ)
        self._labels: list[tuple[QRectF, BandmapEntry]] = []
        self._pressed: BandmapEntry | None = None
        self.hidden_count = 0  # spots in view that didn't fit
        self.setMinimumSize(200, 240)

    # ------------------------------------------------------------------ #
    # data
    # ------------------------------------------------------------------ #
    def set_band(self, band: Band | None) -> None:
        if band == self._band:
            return
        self._band = band
        if band is not None:
            self._span = min(self._span, float(band.high_hz - band.low_hz))
            self._set_center(self._dial if self._dial is not None else band.low_hz)
        self.update()

    def set_entries(self, entries: list[tuple[BandmapEntry, str]]) -> None:
        self._entries = entries
        self.update()

    def set_dial(self, freq_hz: int | None, tolerance_hz: int) -> None:
        """Move the dial marker, scrolling to keep it comfortably in view."""
        moved = freq_hz != self._dial
        self._dial, self._tolerance = freq_hz, tolerance_hz
        if moved and freq_hz is not None and abs(freq_hz - self._center) > self._span * 0.4:
            self._set_center(freq_hz)
        self.update()

    # ------------------------------------------------------------------ #
    # geometry
    # ------------------------------------------------------------------ #
    def _set_center(self, freq_hz: float) -> None:
        if self._band is not None:
            half = self._span / 2
            low, high = self._band.low_hz + half, self._band.high_hz - half
            freq_hz = max(low, min(high, freq_hz)) if low <= high else (low + high) / 2
        self._center = freq_hz
        self.update()

    def _y(self, freq_hz: float) -> float:
        return (freq_hz - self._center) / self._span * self.height() + self.height() / 2

    def _freq(self, y: float) -> float:
        return (y - self.height() / 2) / max(1, self.height()) * self._span + self._center

    def _scale_width(self) -> float:
        return QFontMetricsF(self.font()).horizontalAdvance("14025.00") + 14

    def zoom(self, steps: int) -> None:
        """Zoom in (+) or out (-), around the dial if it's in view."""
        full = float(self._band.high_hz - self._band.low_hz) if self._band else 1e6
        anchor = self._center
        if self._dial is not None and 0 <= self._y(self._dial) <= self.height():
            anchor = self._dial
        self._span = max(MIN_SPAN_HZ, min(full, self._span / _ZOOM**steps))
        self._set_center(anchor)

    # ------------------------------------------------------------------ #
    # painting
    # ------------------------------------------------------------------ #
    def paintEvent(self, _event) -> None:  # noqa: ANN001, N802 - Qt API
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(style.BG_DARK))
        self._labels = []
        self.hidden_count = 0
        if self._band is None:
            p.setPen(QColor(style.TEXT_DIM))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Radio is outside the ham bands")
            return
        scale = self._scale_width()
        self._paint_scale(p, scale)
        if self._dial is not None:
            self._paint_dial(p, scale)
        self._paint_spots(p, scale)

    def _paint_scale(self, p: QPainter, scale: float) -> None:
        fm = QFontMetricsF(self.font())
        rows = max(1.0, self.height() / (fm.height() * 2.5))
        tick = next((t for t in _TICKS_HZ if self._span / t <= rows), _TICKS_HZ[-1])
        decimals = 0 if tick >= 1000 else 1
        first = int(self._freq(0) // tick) * tick
        p.setPen(QPen(QColor(style.BORDER)))
        p.drawLine(QPointF(scale, 0), QPointF(scale, self.height()))
        freq = first
        while freq <= self._freq(self.height()):
            if self._band.low_hz <= freq <= self._band.high_hz:
                y = self._y(freq)
                p.setPen(QColor(style.BORDER))
                p.drawLine(QPointF(scale - 6, y), QPointF(scale, y))
                p.setPen(QColor(style.TEXT_DIM))
                p.drawText(
                    QRectF(0, y - fm.height() / 2, scale - 9, fm.height()),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    f"{freq / 1000:.{decimals}f}",
                )
            freq += tick

    def _paint_dial(self, p: QPainter, scale: float) -> None:
        top, bottom = self._y(self._dial - self._tolerance), self._y(self._dial + self._tolerance)
        band = QColor(style.ACCENT)
        band.setAlpha(45)
        p.fillRect(QRectF(0, top, self.width(), max(2.0, bottom - top)), band)
        y = self._y(self._dial)
        p.setPen(QPen(QColor(style.AMBER), 3))
        p.drawLine(QPointF(scale - 7, y), QPointF(scale + 7, y))

    def _paint_spots(self, p: QPainter, scale: float) -> None:
        font = p.font()
        fm = QFontMetricsF(font)
        row = fm.height() + 2
        low, high = self._freq(0), self._freq(self.height())
        shown = [(e, s) for e, s in self._entries if low <= e.freq_hz <= high]
        room = max(1, int(self.height() // row))
        if len(shown) > room:  # keep those nearest the dial (or the middle)
            self.hidden_count = len(shown) - room
            focus = self._dial if self._dial and low <= self._dial <= high else self._center
            shown = sorted(shown, key=lambda es: abs(es[0].freq_hz - focus))[:room]
            shown.sort(key=lambda es: (es[0].freq_hz, es[0].call))
        ys = [self._y(e.freq_hz) for e, _s in shown]
        colors = {WORKED: style.TEXT_DIM, MULT: style.MULT, NEW: style.ACCENT}
        text_x = scale + 30
        for (entry, status), true_y, y in zip(
            shown, ys, layout_labels(ys, self.height(), row), strict=True
        ):
            color = QColor(colors[status])
            if status == WORKED:
                color.setAlpha(150)
            p.setPen(QPen(color, 1))
            p.drawLine(QPointF(scale, true_y), QPointF(scale + 8, true_y))
            p.drawLine(QPointF(scale + 8, true_y), QPointF(text_x - 4, y))
            font.setBold(status == MULT)
            font.setStrikeOut(status == WORKED)
            p.setFont(font)
            text = entry.call
            rect = QRectF(text_x, y - row / 2, self.width() - text_x, row)
            p.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
            if entry.park is not None:
                font.setBold(False)
                font.setStrikeOut(False)
                offset = QFontMetricsF(p.font()).horizontalAdvance(text + "  ")
                p.setFont(font)
                p.setPen(QColor(style.TEXT_DIM))
                p.drawText(
                    rect.adjusted(offset, 0, 0, 0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    entry.park.ref,
                )
            self._labels.append((rect, entry))
        font.setBold(False)
        font.setStrikeOut(False)
        p.setFont(font)
        if self.hidden_count:
            p.setPen(QColor(style.TEXT_DIM))
            p.drawText(
                self.rect().adjusted(0, 0, -6, -4),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                f"+{self.hidden_count} more: zoom in",
            )

    # ------------------------------------------------------------------ #
    # interaction
    # ------------------------------------------------------------------ #
    def entry_at(self, pos: QPointF) -> BandmapEntry | None:
        return next((e for rect, e in self._labels if rect.contains(pos)), None)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._pressed = self.entry_at(event.position())
        if self._pressed is not None:
            if self.on_work is not None:
                self.on_work(self._pressed, False)
        elif (
            self._band is not None
            and event.position().x() <= self._scale_width()
            and self.on_tune is not None
        ):
            self.on_tune(int(round(self._freq(event.position().y()), -1)))

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        # The first click may have scrolled the map, so use the spot it landed on
        # rather than whatever is under the pointer now.
        if event.button() == Qt.MouseButton.LeftButton and self._pressed is not None:
            if self.on_work is not None:
                self.on_work(self._pressed, True)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 - Qt API
        delta = event.angleDelta().y()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if delta:
                self.zoom(1 if delta > 0 else -1)
        else:
            self._set_center(self._center - delta / 120 * self._span / 10)
        event.accept()

    def contextMenuEvent(self, event) -> None:  # noqa: ANN001, N802 - Qt API
        entry = self.entry_at(QPointF(event.pos()))
        if entry is None or self.on_remove is None:
            return
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.addAction(f"Remove {entry.call}", lambda: self.on_remove(entry))
        if self.on_block is not None:
            menu.addAction(f"Block {entry.call}", lambda: self.on_block(entry, False))
            menu.addAction(
                f"Block spots from {entry.spotter}", lambda: self.on_block(entry, True)
            )
        menu.popup(event.globalPos())

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            entry = self.entry_at(QPointF(event.pos()))
            QToolTip.showText(event.globalPos(), describe(entry) if entry else "", self)
            return True
        return super().event(event)


def describe(entry: BandmapEntry) -> str:
    """Tooltip for a spot: exact frequency, mode, age, spotter and comment."""
    minutes = int((time.monotonic() - entry.heard) // 60)
    age = f"{minutes} min ago" if minutes else "just now"
    # Cluster text comes from strangers: escape it so it can't be read as rich text.
    spotters = len(entry.reports)
    where = ""
    if entry.park is not None:
        park = entry.park
        where = f"<br>{escape(park.ref)} {escape(park.name)}, {escape(' '.join(park.locations))}"
        if park.others:
            where += f"<br>Also {escape(park.others)}"
    return (
        f"<b>{escape(entry.call)}</b> {entry.freq_hz / 1000:.1f} {entry.mode.value}<br>"
        f"Spotted by {escape(entry.spotter)}, {age}"
        f"{f' (heard by {spotters})' if spotters > 1 else ''}<br>{escape(entry.comment)}{where}"
    )
