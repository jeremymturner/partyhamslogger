"""The charts of the Statistics window, painted straight from a stats ``Result``.

Colours follow the *entity*: an operator or band keeps its colour in every panel
and whatever is filtered out, through a shared :class:`ColorBook`. The two
eight-colour sets were checked for colour-blind separation against the panel
backgrounds of the built-in themes; a ninth series is folded into "Other" (see
``stats.compute.MAX_SERIES``), never given a made-up colour.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from partyhams.stats.compute import OTHER, Result, Row, format_value
from partyhams.stats.data import DAY_S, HOUR, TIME, day_label
from partyhams.stats.views import PanelSpec
from partyhams.ui import style

_DARK = ("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263")
_LIGHT = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
#: The strong end of the heat map's single-hue scale; the weak end fades into the panel.
_HEAT_DARK, _HEAT_LIGHT = "#6aabf1", "#0f4a96"

BAR_MAX = 24
GAP = 2
PAD = 8


def _is_dark() -> bool:
    return style.THEMES[style.active_name()].dark


def series_color(slot: int | None) -> QColor:
    """The colour of a palette slot; ``None`` is "Other"."""
    if slot is None:
        return QColor(style.TEXT_DIM)
    return QColor((_DARK if _is_dark() else _LIGHT)[slot])


def mix(a: str, b: str, t: float) -> QColor:
    x, y = QColor(a), QColor(b)
    return QColor(
        round(x.red() + (y.red() - x.red()) * t),
        round(x.green() + (y.green() - x.green()) * t),
        round(x.blue() + (y.blue() - x.blue()) * t),
    )


def heat_color(strength: float) -> QColor:
    """The single-hue scale of heat maps and maps: 0 fades into the panel, 1 is strong."""
    return mix(style.BG_PANEL, _HEAT_DARK if _is_dark() else _HEAT_LIGHT, strength)


def ink_on(fill: QColor) -> QColor:
    """White or near-black, whichever reads better on ``fill``."""

    def channel(v: float) -> float:
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    lum = (
        0.2126 * channel(fill.redF())
        + 0.7152 * channel(fill.greenF())
        + 0.0722 * channel(fill.blueF())
    )
    return QColor("#ffffff") if 1.05 / (lum + 0.05) > (lum + 0.05) / 0.053 else QColor("#111111")


class ColorBook:
    """Remembers which palette slot each value of each dimension wears."""

    def __init__(self) -> None:
        self._slots: dict[tuple[str, object], int] = {}

    def slots(self, dim_id: str, keys: list) -> list[int | None]:
        """One slot per key, all different; a key keeps the slot it had before unless
        two that never appeared together now do."""
        taken: set[int] = set()
        out: dict[object, int | None] = {}
        for key in keys:
            slot = self._slots.get((dim_id, key))
            if key != OTHER and slot is not None and slot not in taken:
                out[key] = slot
                taken.add(slot)
        for key in keys:
            if key == OTHER or key in out:
                continue
            slot = next((s for s in range(len(_DARK)) if s not in taken), None)
            out[key] = slot
            if slot is not None:
                taken.add(slot)
                self._slots[(dim_id, key)] = slot
        return [out.get(key) for key in keys]


def nice_ticks(top: float, count: int) -> list[float]:
    """Round axis values from 0 to at least ``top``, in about ``count`` steps."""
    if top <= 0:
        return [0.0, 1.0]
    rough = top / max(1, count)
    power = 10 ** math.floor(math.log10(rough))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= rough * 0.999)
    return [i * step for i in range(math.ceil(top / step - 1e-9) + 1)]


def _tick_text(value: float, percent: bool) -> str:
    text = f"{value / 1000:g}K" if value >= 10_000 else f"{value:g}"
    return f"{text}%" if percent else text


@dataclass
class _Hit:
    area: QRectF
    tip: str
    row: object = None
    col: object = None


class ChartView(QWidget):
    """Draws one :class:`Result` as bars, lines, a heat map or big numbers."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(80, 40)
        #: Called with (group value, split value) when a mark is clicked.
        self.on_pick: Callable[[object, object], None] | None = None
        self.result = Result()
        self.spec = PanelSpec()
        self.previous: dict[object, float | None] = {}
        self._colors: list[QColor] = []
        self._hits: list[_Hit] = []
        self._hover: _Hit | None = None
        self._crosshair: tuple[QRectF, list[float]] | None = None  # plot, x per row
        self._hover_row: int | None = None

    def set_data(
        self,
        spec: PanelSpec,
        result: Result,
        book: ColorBook,
        previous: dict[object, float | None] | None = None,
    ) -> None:
        self.spec, self.result, self.previous = spec, result, previous or {}
        keys = [c.key for c in result.columns]
        # One series is always the first colour: there's nothing to tell apart.
        slots = book.slots(spec.split, keys) if result.split and spec.chart != "heatmap" else [0]
        self._colors = [series_color(s) for s in slots]
        self.setAccessibleName(self._describe())
        self.update()

    def _describe(self) -> str:
        r = self.result
        if r.message:
            return r.message
        rows = ", ".join(f"{row.long} {r.format(row.total)}" for row in r.rows[:12])
        return f"{r.measure.label}: {rows}"

    # ------------------------------------------------------------------ #
    # painting
    # ------------------------------------------------------------------ #
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(style.BG_PANEL))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._hits, self._crosshair = [], None
        area = QRectF(self.rect()).adjusted(PAD, 2, -PAD, -PAD)
        if self.result.message or not self.result.rows:
            p.setPen(QColor(style.TEXT_DIM))
            flags = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap
            p.drawText(area, int(flags), self.result.message or "Nothing to show.")
            return
        p.setFont(self._small())
        if self.spec.chart == "number":
            self._paint_numbers(p, area)
            return
        if self.spec.chart == "heatmap":
            self._paint_heatmap(p, area)
            return
        area = self._paint_legend(p, area)
        if self.spec.chart == "line" and self.result.ordered and len(self.result.rows) > 1:
            self._paint_lines(p, area)
        elif self.result.ordered:
            self._paint_columns(p, area)
        else:
            self._paint_bars(p, area)

    def _small(self) -> QFont:
        font = QFont(self.font())
        size = font.pixelSize() if font.pixelSize() > 0 else style.active_font()[1]
        font.setPixelSize(max(9, size - 1))
        return font

    def _stacked(self) -> bool:
        return self.result.split and self.spec.stacked and self.result.stackable

    def _paint_legend(self, p: QPainter, area: QRectF) -> QRectF:
        if not self.result.split:
            return area
        fm = p.fontMetrics()
        x, y, line = area.left(), area.top(), fm.height() + 4
        for column, color in zip(self.result.columns, self._colors, strict=True):
            text = fm.elidedText(column.label, Qt.TextElideMode.ElideRight, 140)
            width = 14 + fm.horizontalAdvance(text) + 14
            if x + width > area.right() and x > area.left():
                x, y = area.left(), y + line
            swatch = QRectF(x, y + (fm.height() - 9) / 2, 9, 9)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(swatch, 2, 2)
            p.setPen(QColor(style.TEXT))
            p.drawText(QPointF(x + 14, y + fm.ascent()), text)
            tip = f"{column.long or column.label}"
            self._hits.append(_Hit(QRectF(x, y, width - 6, line), tip, None, column.key))
            x += width
        return area.adjusted(0, y + line + 2 - area.top(), 0, 0)

    def _tip(self, row: Row, n: int | None) -> str:
        """Tooltip for a mark: what it is, its value, and the row's total if split."""
        r = self.result
        name = f"<b>{esc(row.long)}</b>{' (partial)' if row.partial else ''}"
        unit = r.measure.label
        if n is None or not r.split:
            return f"{name}<br>{unit}: <b>{r.format(row.total)}</b>"
        column = r.columns[n]
        lines = [name, f"{esc(column.long)}: <b>{r.format(row.values[n])}</b> ({unit})"]
        lines.append(f"All together: {r.format(row.total)}")
        return "<br>".join(lines)

    @staticmethod
    def _bar(p: QPainter, rect: QRectF, color: QColor, end: str) -> None:
        """A bar with its data end rounded ("right" / "top"), or square ("")."""
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        radius = min(4.0, rect.width() / 2, rect.height() / 2)
        if not end or radius < 1:
            p.drawRect(rect)
            return
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        path.addRoundedRect(rect, radius, radius)
        if end == "right":
            path.addRect(QRectF(rect.left(), rect.top(), rect.width() - radius, rect.height()))
        else:
            path.addRect(
                QRectF(rect.left(), rect.top() + radius, rect.width(), rect.height() - radius)
            )
        p.drawPath(path)

    # --- horizontal bars: one per operator, band, section… ------------------ #
    def _paint_bars(self, p: QPainter, area: QRectF) -> None:
        r, fm = self.result, p.fontMetrics()
        stacked = self._stacked() or not r.split
        series = 1 if stacked else len(r.columns)
        least = max(fm.height() + 3, series * 5 + 5)
        room = max(1, int(area.height() // least))
        rows = r.rows
        if len(rows) > room or r.matched > len(rows):  # leave a line to say what's missing
            room = max(1, int((area.height() - fm.height() - 2) // least))
            rows = rows[:room]
            self._footnote(p, area, f"{len(rows)} of {r.matched} shown")
            area = area.adjusted(0, 0, 0, -fm.height() - 2)
        slot = min(area.height() / len(rows), max(34.0, series * 14 + 10))
        label_w = min(
            max(fm.horizontalAdvance(row.label) for row in rows) + 10, area.width() * 0.38
        )
        value_w = max(fm.horizontalAdvance(r.format(row.total)) for row in rows) + 10
        if not stacked:
            value_w = (
                max(fm.horizontalAdvance(r.format(v)) for row in rows for v in row.values) + 10
            )
        left = area.left() + label_w
        width = max(10.0, area.width() - label_w - value_w)
        top = (
            max(
                ((row.total or 0) if stacked else max((v or 0) for v in row.values)) for row in rows
            )
            or 1.0
        )
        for n, row in enumerate(rows):
            y = area.top() + n * slot
            band = QRectF(area.left(), y, area.width(), slot)
            p.setPen(QColor(style.TEXT))
            text = fm.elidedText(row.label, Qt.TextElideMode.ElideRight, int(label_w - 8))
            p.drawText(
                QRectF(area.left(), y, label_w - 8, slot),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                text,
            )
            self._hits.append(_Hit(band, self._tip(row, None), row.key))
            if stacked:
                thick = min(BAR_MAX, slot - max(GAP, slot * 0.25))
                box = QRectF(left, y + (slot - thick) / 2, width * (row.total or 0) / top, thick)
                self._stack(p, box, row, "right")
                x = box.right()
                self._value(p, QRectF(x + 6, y, value_w, slot), r.format(row.total))
            else:
                thick = min(12.0, (slot - 6) / series - 1)
                y0 = y + (slot - series * (thick + 1)) / 2
                for i, value in enumerate(row.values):
                    box = QRectF(left, y0 + i * (thick + 1), width * (value or 0) / top, thick)
                    if value:
                        self._bar(p, box, self._colors[i], "right")
                        if thick >= fm.height() - 5:
                            self._value(
                                p, QRectF(box.right() + 6, box.top() - 4, value_w, thick + 8),
                                r.format(value),
                            )  # fmt: skip
                    hit = QRectF(left, box.top(), width, thick + 1)
                    self._hits.append(_Hit(hit, self._tip(row, i), row.key, r.columns[i].key))
        p.setPen(QPen(QColor(style.BORDER), 1))
        p.drawLine(QPointF(left, area.top()), QPointF(left, area.top() + slot * len(rows)))

    def _stack(self, p: QPainter, box: QRectF, row: Row, end: str) -> None:
        """One bar, or its split parts end to end with a thin gap between them."""
        if not self.result.split:
            if box.width() > 0 and box.height() > 0:
                self._bar(p, box, self._colors[0], end)
            return
        whole = sum(v or 0 for v in row.values)
        if whole <= 0:
            return
        across = end == "right"
        length = box.width() if across else box.height()
        last = max(i for i, v in enumerate(row.values) if v)
        at = 0.0
        for i, value in enumerate(row.values):
            if not value:
                continue
            size = length * value / whole
            drawn = size if i == last else max(size - GAP, min(size, 1.0))
            part = (
                QRectF(box.left() + at, box.top(), drawn, box.height())
                if across
                else QRectF(box.left(), box.bottom() - at - drawn, box.width(), drawn)
            )
            self._bar(p, part, self._colors[i], end if i == last else "")
            self._hits.append(_Hit(part, self._tip(row, i), row.key, self.result.columns[i].key))
            at += size

    @staticmethod
    def _value(p: QPainter, rect: QRectF, text: str) -> None:
        p.setPen(QColor(style.TEXT_DIM))
        p.drawText(rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)

    @staticmethod
    def _footnote(p: QPainter, area: QRectF, text: str) -> None:
        p.setPen(QColor(style.TEXT_DIM))
        flags = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom
        p.drawText(area, int(flags), text)

    # --- along time: columns and lines -------------------------------------- #
    def _axes(self, p: QPainter, area: QRectF, top: float) -> tuple[QRectF, float]:
        """Gridlines and both axes' labels. Returns the plot area and its top value."""
        r, fm = self.result, p.fontMetrics()
        dated = self.spec.group == TIME and 0 < r.bucket_s < DAY_S
        dated = dated and r.rows[0].key // DAY_S != r.rows[-1].key // DAY_S
        bottom = fm.height() * (2 if dated else 1) + 6
        ticks = nice_ticks(top, max(2, int((area.height() - bottom) / 45)))
        left = max(fm.horizontalAdvance(_tick_text(t, r.percent)) for t in ticks) + 8
        plot = area.adjusted(left, fm.height() / 2, -4, -bottom)
        for tick in ticks:
            y = plot.bottom() - plot.height() * tick / ticks[-1]
            p.setPen(QPen(QColor(style.BORDER), 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QColor(style.TEXT_DIM))
            p.drawText(
                QRectF(area.left(), y - fm.height() / 2, left - 6, fm.height()),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                _tick_text(tick, r.percent),
            )
        # Time labels: as many as fit, on round steps.
        step_w = plot.width() / len(r.rows)
        widest = max(fm.horizontalAdvance(row.label) for row in r.rows) + 12
        every = next(
            (n for n in (1, 2, 3, 4, 6, 8, 12, 16, 24, 48, 96) if n * step_w >= widest), 192
        )
        last_day, day_free = None, -math.inf
        for n, row in enumerate(r.rows):
            x = plot.left() + (n + 0.5) * step_w
            nth = row.key // r.bucket_s if r.bucket_s else n
            if nth % every == 0:
                box = QRectF(x - widest / 2, plot.bottom() + 4, widest, fm.height())
                p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), row.label)
            if dated and row.key // DAY_S != last_day:
                last_day = row.key // DAY_S
                text = day_label(row.key)
                start = max(plot.left() + n * step_w, day_free)
                if start + fm.horizontalAdvance(text) <= area.right():
                    p.drawText(QPointF(start, plot.bottom() + 4 + fm.height() + fm.ascent()), text)
                    day_free = start + fm.horizontalAdvance(text) + 10
        return plot, ticks[-1]

    def _paint_columns(self, p: QPainter, area: QRectF) -> None:
        r = self.result
        stacked = self._stacked() or not r.split
        peak = max(
            ((row.total or 0) if stacked else max((v or 0) for v in row.values)) for row in r.rows
        )
        plot, top = self._axes(p, area, peak)
        step = plot.width() / len(r.rows)
        for n, row in enumerate(r.rows):
            x = plot.left() + n * step
            self._hits.append(
                _Hit(QRectF(x, plot.top(), step, plot.height()), self._row_tip(row), row.key)
            )
            p.setOpacity(0.55 if row.partial else 1.0)  # still filling up
            if stacked:
                thick = min(BAR_MAX, max(1.0, step - GAP))
                height = plot.height() * (row.total or 0) / top
                box = QRectF(x + (step - thick) / 2, plot.bottom() - height, thick, height)
                self._stack(p, box, row, "top")
            else:
                thick = min(BAR_MAX, max(1.0, step * 0.85 / len(r.columns)))
                x0 = x + (step - thick * len(r.columns)) / 2
                for i, value in enumerate(row.values):
                    if value:
                        height = plot.height() * value / top
                        box = QRectF(
                            x0 + i * thick, plot.bottom() - height,
                            max(1.0, thick - GAP), height,
                        )  # fmt: skip
                        self._bar(p, box, self._colors[i], "top")
                        self._hits.append(_Hit(box, self._tip(row, i), row.key, r.columns[i].key))
            p.setOpacity(1.0)
        p.setPen(QPen(QColor(style.TEXT_DIM), 1))
        p.drawLine(plot.bottomLeft(), plot.bottomRight())

    def _paint_lines(self, p: QPainter, area: QRectF) -> None:
        r = self.result
        peak = max((v or 0) for row in r.rows for v in row.values)
        plot, top = self._axes(p, area, peak)
        step = plot.width() / len(r.rows)
        xs = [plot.left() + (n + 0.5) * step for n in range(len(r.rows))]
        self._crosshair = (plot, xs)

        def y_of(value: float | None) -> float:
            return plot.bottom() - plot.height() * (value or 0) / top

        for i in range(len(r.columns)):
            path, drawing = QPainterPath(), False
            for n, row in enumerate(r.rows):
                if row.values[i] is None:  # outside the log: a gap, not a zero
                    drawing = False
                    continue
                point = QPointF(xs[n], y_of(row.values[i]))
                path.lineTo(point) if drawing else path.moveTo(point)
                drawing = True
            pen = QPen(self._colors[i], 2)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        at = self._hover_row if self._hover_row is not None else len(r.rows) - 1
        if not 0 <= at < len(r.rows):
            return
        if self._hover_row is not None:
            p.setPen(QPen(QColor(style.TEXT_DIM), 1))
            p.drawLine(QPointF(xs[at], plot.top()), QPointF(xs[at], plot.bottom()))
        for i, value in enumerate(r.rows[at].values):
            if value is None:
                continue
            p.setPen(QPen(QColor(style.BG_PANEL), 2))
            p.setBrush(self._colors[i])
            p.drawEllipse(QPointF(xs[at], y_of(value)), 5, 5)

    def _row_tip(self, row: Row) -> str:
        """Every series at one point in time."""
        r = self.result
        if not r.split:
            return self._tip(row, None)
        head = f"<b>{esc(row.long)}</b>{' (partial)' if row.partial else ''} — {r.measure.label}"
        cells = "".join(
            f"<tr><td><span style='color:{color.name()}'>■</span> {esc(c.long)}&nbsp;&nbsp;</td>"
            f"<td align='right'><b>{r.format(v)}</b></td></tr>"
            for c, v, color in zip(r.columns, row.values, self._colors, strict=True)
            if v
        )
        total = f"<tr><td>All together&nbsp;&nbsp;</td><td align='right'>{r.format(row.total)}</td>"
        return f"{head}<table>{cells}{total}</tr></table>"

    # --- heat map ----------------------------------------------------------- #
    def _paint_heatmap(self, p: QPainter, area: QRectF) -> None:
        r, fm = self.result, p.fontMetrics()
        least, head = fm.height() + 3, fm.height() + 4
        rows = r.rows
        room = max(1, int((area.height() - head) // least))
        if len(rows) > room or r.matched > len(rows):
            room = max(1, int((area.height() - head - fm.height() - 2) // least))
            rows = rows[:room]
            self._footnote(p, area, f"{len(rows)} of {r.matched} shown")
            area = area.adjusted(0, 0, 0, -fm.height() - 2)
        label_w = min(max(fm.horizontalAdvance(x.label) for x in rows) + 10, area.width() * 0.35)
        grid = area.adjusted(label_w, head, 0, 0)
        cell_h = min(grid.height() / len(rows), 40.0)
        cell_w = grid.width() / len(r.columns)
        peak = max((v or 0) for row in rows for v in row.values) or 1.0
        gap = GAP if min(cell_w, cell_h) > 6 else 0

        p.setPen(QColor(style.TEXT_DIM))
        widest = max(fm.horizontalAdvance(c.label) for c in r.columns) + 8
        every = max(1, math.ceil(widest / cell_w))
        for i, column in enumerate(r.columns):
            if i % every == 0:
                x = grid.left() + i * cell_w
                if every == 1:
                    box = QRectF(x, area.top(), cell_w, fm.height())
                    p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), column.label)
                elif x + widest <= area.right() + 8:
                    p.drawText(QPointF(x, area.top() + fm.ascent()), column.label)
        # Print the numbers only where every one of them fits.
        text_w = max(fm.horizontalAdvance(r.format(v)) for row in rows for v in row.values)
        written = text_w + 6 <= cell_w - gap
        for n, row in enumerate(rows):
            y = grid.top() + n * cell_h
            p.setPen(QColor(style.TEXT))
            p.drawText(
                QRectF(area.left(), y, label_w - 8, cell_h),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                fm.elidedText(row.label, Qt.TextElideMode.ElideRight, int(label_w - 8)),
            )
            for i, value in enumerate(row.values):
                box = QRectF(grid.left() + i * cell_w, y, cell_w - gap, cell_h - gap)
                fill = heat_color(0.12 + 0.88 * value / peak) if value else QColor(style.BG)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fill)
                p.drawRect(box)
                if value and written:
                    p.setPen(ink_on(fill))
                    p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), r.format(value))
                hit = QRectF(box.left(), box.top(), cell_w, cell_h)
                self._hits.append(_Hit(hit, self._tip(row, i), row.key, r.columns[i].key))

    # --- big numbers -------------------------------------------------------- #
    def _paint_numbers(self, p: QPainter, area: QRectF) -> None:
        r = self.result
        rows = r.rows[:12]
        across = 1 if len(rows) == 1 else max(1, min(len(rows), int(area.width() // 120)))
        down = math.ceil(len(rows) / across)
        w, h = area.width() / across, area.height() / down
        small = self._small()
        for n, row in enumerate(rows):
            box = QRectF(area.left() + (n % across) * w, area.top() + (n // across) * h, w - 6, h)
            p.setFont(small)
            fm = p.fontMetrics()
            label = row.label if self.spec.group else ""
            change = self._change(row)
            lines = (1 if label else 0) + (1 if change else 0)
            size = max(16, min(56, int((h - lines * fm.height()) * 0.72)))
            text = r.format(row.total)
            big = QFont(small)
            big.setWeight(QFont.Weight.DemiBold)
            big.setPixelSize(size)
            p.setFont(big)
            while size > 14 and p.fontMetrics().horizontalAdvance(text) > box.width():
                size -= 2
                big.setPixelSize(size)
                p.setFont(big)
            block = p.fontMetrics().height() + lines * fm.height()
            y = box.top() + max(0.0, (h - block) / 2)
            if label:
                p.setFont(small)
                p.setPen(QColor(style.TEXT_DIM))
                shown = fm.elidedText(label, Qt.TextElideMode.ElideRight, int(box.width()))
                p.drawText(QPointF(box.left(), y + fm.ascent()), shown)
                y += fm.height()
            p.setFont(big)
            p.setPen(QColor(style.TEXT))
            p.drawText(QPointF(box.left(), y + p.fontMetrics().ascent()), text)
            y += p.fontMetrics().height()
            if change:
                p.setFont(small)
                p.setPen(QColor(style.TEXT_DIM))
                shown = fm.elidedText(change, Qt.TextElideMode.ElideRight, int(box.width()))
                p.drawText(QPointF(box.left(), y + fm.ascent()), shown)
            self._hits.append(_Hit(box, self._tip(row, None), row.key))

    def _change(self, row: Row) -> str:
        """``▲ 12 vs the time before``, for a "last N hours" panel."""
        before = self.previous.get(row.key)
        if not self.previous or self.result.percent:
            return ""
        delta = (row.total or 0) - (before or 0)
        arrow = "▲" if delta > 0 else "▼" if delta < 0 else "="
        amount = format_value(abs(delta), self.result.measure)
        same = amount == format_value(0.0, self.result.measure)
        return "= same as the time before" if same else f"{arrow} {amount} vs the time before"

    # ------------------------------------------------------------------ #
    # mouse
    # ------------------------------------------------------------------ #
    def _hit_at(self, pos: QPointF) -> _Hit | None:
        return next((h for h in reversed(self._hits) if h.area.contains(pos)), None)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        pos, tip, row_at = event.position(), "", None
        if self._crosshair is not None:
            plot, xs = self._crosshair
            if plot.contains(pos):
                row_at = min(range(len(xs)), key=lambda n: abs(xs[n] - pos.x()))
                tip = self._row_tip(self.result.rows[row_at])
        hit = self._hit_at(pos) if row_at is None else None
        if hit is not None:
            tip = hit.tip
        if row_at != self._hover_row:
            self._hover_row = row_at
            self.update()
        can_pick = hit is not None and self.on_pick is not None and self._pickable(hit)
        self.setCursor(
            Qt.CursorShape.PointingHandCursor if can_pick else Qt.CursorShape.ArrowCursor
        )
        if tip:
            QToolTip.showText(event.globalPosition().toPoint(), tip, self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, _event) -> None:  # noqa: N802 - Qt API
        self._hover_row = None
        self.update()

    def _pickable(self, hit: _Hit) -> bool:
        by_row = hit.row is not None and self.spec.group not in ("", TIME, HOUR)
        by_col = hit.col not in (None, OTHER) and self.spec.split not in ("", TIME, HOUR)
        return by_row or by_col

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        if event.button() != Qt.MouseButton.LeftButton or self.on_pick is None:
            return
        hit = self._hit_at(event.position())
        if hit is not None and self._pickable(hit):
            self.on_pick(hit.row, None if hit.col == OTHER else hit.col)


def esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;")
