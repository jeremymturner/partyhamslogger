"""The map panel of the Statistics window: World, Continent or Country.

Areas are shaded by value in one hue. In the Country view, ARRL sections (or grid
squares) are dots sized by value on top. Projected outlines are kept, so a live redraw
only recolours them.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QTransform,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from partyhams.stats.compute import Row
from partyhams.stats.data import Dataset
from partyhams.stats.geo import (
    DIVIDED,
    atlas,
    continents,
    country_box,
    country_of,
    name_of,
    position,
)
from partyhams.stats.labels import Box, Interior
from partyhams.stats.maps import MapResult, PlaceDetails, area_choices, color_steps, step_of
from partyhams.stats.views import MAP_VIEWS, PanelSpec
from partyhams.ui import style
from partyhams.ui.stats_charts import ColorBook, esc, heat_color, ink_on, mix, series_color
from partyhams.ui.stats_map_details import MapDetails

#: (west, south, east, north) of each continent's map. East may pass 180.
_CONTINENT_BOXES = {
    "NA": (-165, 8, -55, 70),
    "SA": (-82, -55, -34, 13),
    "EU": (-24, 34, 48, 71),
    "AF": (-19, -35, 52, 37),
    "AS": (28, -10, 148, 72),
    "OC": (95, -48, 230, 24),
    "AN": (-180, -90, 180, -62),
}
_LOWER_48 = (-124.8, 24.5, -67.0, 49.4)
#: Alaska and Hawaii go in boxes at the lower left of the US map: their own box, then
#: where it goes as fractions of the panel (x, y, width, height).
_US_INSETS = (
    ("US-AK", (-170, 53, -132, 71.4), (0.0, 0.70, 0.19, 0.30)),
    ("US-HI", (-160.4, 18.8, -154.7, 22.3), (0.20, 0.82, 0.11, 0.18)),
)
#: Places up to this many pixels across may have their label beside them, on the water:
#: as close as there's room for, with a line back to the place.
_BESIDE_MAX = 110
_BESIDE_GAPS = (0, 12, 26, 42, 60)
_DIRECTIONS = [(math.cos(math.radians(a)), math.sin(math.radians(a))) for a in range(0, 360, 30)]
_WORLD_SOUTH, _WORLD_NORTH = -57, 84
_DOT = 4.0
_SPOT_MIN, _SPOT_MAX = 3.5, 13.0
#: The least height a map keeps when a place's details open under it: the panel grows.
_MAP_WITH_DETAILS = 320
#: With more circles than this (grid squares, in a VHF contest) their names would be a
#: blur, and finding room for them would hold up logging.
_NAMED_SPOTS = 60

# Robinson's projection: (length of the parallel, its distance from the equator) for
# every 5 degrees of latitude.
_ROBINSON = (
    (1.0, 0.0), (0.9986, 0.062), (0.9954, 0.124), (0.99, 0.186), (0.9822, 0.248),
    (0.973, 0.31), (0.96, 0.372), (0.9427, 0.434), (0.9216, 0.4958), (0.8962, 0.5571),
    (0.8679, 0.6176), (0.835, 0.6769), (0.7986, 0.7346), (0.7597, 0.7903), (0.7186, 0.8435),
    (0.6732, 0.8936), (0.6213, 0.9394), (0.5722, 0.9761), (0.5322, 1.0),
)  # fmt: skip

Project = Callable[[float, float], tuple[float, float]]  # (lon, lat) -> (x, y down)


def robinson(lon: float, lat: float) -> tuple[float, float]:
    at = min(abs(lat), 89.999) / 5
    low = int(at)
    (l0, d0), (l1, d1) = _ROBINSON[low], _ROBINSON[low + 1]
    part = at - low
    y = 1.3523 * (d0 + (d1 - d0) * part)
    return 0.8487 * (l0 + (l1 - l0) * part) * math.radians(lon), -y if lat >= 0 else y


def equal_area(lon0: float, lat0: float) -> Project:
    """Lambert's azimuthal equal-area projection around a point: little distortion
    nearby, and shaded areas can be compared fairly."""
    sin0, cos0 = math.sin(math.radians(lat0)), math.cos(math.radians(lat0))

    def project(lon: float, lat: float) -> tuple[float, float]:
        d, sin1 = math.radians(lon - lon0), math.sin(math.radians(lat))
        cos1 = math.cos(math.radians(lat))
        k = math.sqrt(2 / max(1e-6, 1 + sin0 * sin1 + cos0 * cos1 * math.cos(d)))
        return k * cos1 * math.sin(d), -k * (cos0 * sin1 - sin0 * cos1 * math.cos(d))

    return project


@dataclass(frozen=True)
class Frame:
    """One projected map: the whole panel, or an inset."""

    project: Project
    bounds: QRectF
    paths: dict[str, QPainterPath]  # by land or region id
    interiors: dict[str, Interior]  # worked out as labels need them
    place: tuple[float, float, float, float] | None = None  # an inset's part of the panel


def _bounds(project: Project, box: tuple[float, float, float, float]) -> QRectF:
    west, south, east, north = box
    steps = [i / 24 for i in range(25)]
    edge = [project(west + (east - west) * a, lat) for a in steps for lat in (south, north)]
    edge += [project(lon, south + (north - south) * a) for a in steps for lon in (west, east)]
    xs, ys = [p[0] for p in edge], [p[1] for p in edge]
    return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def _path(rings, project: Project, bounds: QRectF) -> QPainterPath | None:
    """The outline, or None if none of it is on the map."""
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    seen = False
    for ring in rings:
        points = [project(lon, lat) for lon, lat in ring]
        # Far round the globe the projection smears shapes over the whole map.
        if any(x * x + y * y > 3.7 for x, y in points) and project is not robinson:
            continue
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        box = QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        if not box.intersects(bounds):
            continue
        seen = True
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
        path.closeSubpath()
    return path if seen else None


def _frame(project: Project, box, shapes, place=None) -> Frame:
    bounds = _bounds(project, box)
    # A panel is rarely the map's own shape, so have what's beyond the edges ready too.
    wide, tall = bounds.width() * 1.5, bounds.height() * 1.5
    seen = bounds.adjusted(-wide, -tall, wide, tall) if place is None else bounds
    paths = {s.id: path for s in shapes if (path := _path(s.rings, project, seen)) is not None}
    return Frame(project, bounds, paths, {}, place)


@lru_cache(maxsize=24)
def frames(view: str, area: str, polar: bool = False) -> tuple[Frame, ...]:
    """The projected maps for a view. ``polar`` adds Antarctica to the world."""
    lands, regions = atlas().lands, atlas().regions
    if view == "world":
        shapes = [s for s in lands.values() if polar or s.country != "ATA"]
        south = -89 if polar else _WORLD_SOUTH
        return (_frame(robinson, (-180, south, 180, _WORLD_NORTH), shapes),)
    # States and provinces stand in for the countries they make up.
    whole = [s for s in lands.values() if s.country not in DIVIDED or not s.rings]
    parts = list(regions.values())
    if view == "country" and area == "USA":
        project = equal_area(-96, 38)
        inset = {state for state, _box, _place in _US_INSETS}
        parts = [s for s in parts if s.id not in inset]
        out = [_frame(project, _LOWER_48, [*whole, *parts])]
        for state, box, place in _US_INSETS:
            middle = equal_area((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
            out.append(_frame(middle, box, [regions[state]], place))
        return tuple(out)
    box = _CONTINENT_BOXES[area] if view == "continent" else country_box(area)
    middle = (0, -90) if area == "AN" else ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    return (_frame(equal_area(*middle), box, [*whole, *parts]),)


def _size(lines: list[str], font: QFont) -> tuple[float, float]:
    """The room some lines of text need, with a little air."""
    fm = QFontMetrics(font)
    return max(map(fm.horizontalAdvance, lines)) + 3, (
        len(lines) - 1
    ) * fm.height() + fm.capHeight() + 4


def _edge_towards(box: QRectF, point: QPointF) -> QPointF:
    """The spot on the edge of ``box`` closest to ``point``."""
    return QPointF(
        min(box.right(), max(box.left(), point.x())), min(box.bottom(), max(box.top(), point.y()))
    )


def _touch(a: Box, b: Box) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


@dataclass
class _Spot:
    center: QPointF
    radius: float
    row: Row
    dim: str
    text: str = ""  # its value, if that fits inside


@dataclass
class _Label:
    center: QPointF
    lines: list[str]
    font: QFont
    ink: QColor
    line: tuple[QPointF, QPointF] | None = None  # pointing at the place, if it's apart
    boxed: bool = False  # on a plain background, where it crosses a coast or border


class MapCanvas(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(120, 80)
        #: Called with a country's code when it's clicked on a wider map…
        self.on_open: Callable[[str], None] | None = None
        #: …and with (dimension, value) for a place on a country's own map, or a worked
        #: one too small to have a map.
        self.on_pick: Callable[[str, str], None] | None = None
        self.result = MapResult()
        self._rows: dict[str, Row] = {}
        self._spot_rows: dict[str, Row] = {}
        self.selected: tuple[str, str] | None = None  # (dimension, value), outlined
        self._double = False  # the next release ends a double-click
        self._steps: list[float] = []
        self._drawn: list[tuple[Frame, QTransform]] = []
        self._spots: list[_Spot] = []
        self._labels: list[_Label] = []
        self._shown: tuple = ()  # every place and its value
        self._laid_out: tuple | None = None  # what the spots and labels were placed for

    def set_data(self, result: MapResult) -> None:
        self.result = result
        self._rows = {row.key: row for row in result.areas.rows}
        self._spot_rows = {row.key: row for row in result.spots.rows}
        self._steps = color_steps([row.total or 0 for row in result.areas.rows])
        self._shown = (
            result.view,
            result.area,
            result.areas.measure.id,
            tuple((row.key, row.total) for row in result.areas.rows),
            tuple((row.key, row.total) for row in result.spots.rows),
        )
        best = ", ".join(
            f"{row.long} {result.areas.format(row.total)}" for row in result.areas.rows[:12]
        )
        self.setAccessibleName(f"Map of {result.area_name}. {best or result.message}")
        self.update()

    @property
    def _dim(self) -> str:
        return "land" if self.result.view == "world" else "unit"

    # ------------------------------------------------------------------ #
    # painting
    # ------------------------------------------------------------------ #
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(style.BG_PANEL))
        self._drawn = []
        font = QFont(self.font())
        font.setPixelSize(max(9, style.active_font()[1] - 1))
        p.setFont(font)
        line = p.fontMetrics().height()
        room = QRectF(self.rect()).adjusted(8, 2, -8, -8)
        area = room.adjusted(0, 0, 0, -line - 8)
        r = self.result
        polar = any(k.startswith("ATA") for k in self._rows)
        dots: list[tuple[Row, QPointF]] = []
        for frame in frames(r.view, r.area, polar):
            dots += self._paint_frame(p, frame, area)
        small = QFont(font)
        small.setPixelSize(max(8, font.pixelSize() - 3))
        # Finding room for the numbers is the slow part, so only when something changed.
        laid_out = (self._shown, self.width(), self.height(), font.key(), style.active_name())
        if laid_out != self._laid_out:
            self._laid_out = laid_out
            self._spots = []
            self._place_spots(QFontMetrics(small), area)
            self._place_labels([font, small], area, dots)
            if len(self._spots) <= _NAMED_SPOTS:
                self._name_spots(small, area)
            self._spots += [_Spot(at, _DOT + 3, row, self._dim) for row, at in dots]
        for label in self._labels:
            if label.line is not None:
                p.setPen(QPen(QColor(style.TEXT_DIM), 1))
                p.drawLine(*label.line)
        for row, at in dots:  # places too small to see: a dot in the same shade
            self._dot(p, at, _DOT, self._shade(row.total or 0))
        self._paint_selected(p, area)
        self._paint_spots(p, small)
        for label in self._labels:
            self._paint_label(p, label)
        p.setFont(font)
        self._paint_legend(p, room, line)
        if r.message:
            p.setPen(QColor(style.TEXT))
            box = p.fontMetrics().boundingRect(r.message).adjusted(-10, -6, 10, 6)
            box.moveCenter(area.center().toPoint())
            p.fillRect(box, QColor(style.BG_PANEL))
            p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), r.message)

    def _paint_selected(self, p: QPainter, area: QRectF) -> None:
        """Outline the place whose details are showing."""
        if self.selected is None:
            return
        dim, key = self.selected
        pen = QPen(QColor(style.AMBER), 2.5)
        pen.setCosmetic(True)
        p.save()
        p.setClipRect(area)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for spot in self._spots:
            if (spot.dim, spot.row.key) == (dim, key):
                p.drawEllipse(spot.center, spot.radius + 2, spot.radius + 2)
        if dim == self._dim:
            for frame, to_screen in self._drawn:
                if key in frame.paths:
                    p.setTransform(to_screen)
                    p.drawPath(frame.paths[key])
                    p.resetTransform()
        p.restore()

    def _shade(self, value: float) -> QColor:
        step = step_of(value, self._steps)
        return heat_color(0.38 + 0.62 * step / max(1, len(self._steps) - 1))

    def _paint_frame(self, p: QPainter, frame: Frame, area: QRectF) -> list[tuple[Row, QPointF]]:
        """Shade one map; returns the worked places too small to see on it."""
        box = area
        if frame.place is not None:
            x, y, w, h = frame.place
            box = QRectF(
                area.left() + x * area.width(), area.top() + y * area.height(),
                w * area.width(), h * area.height(),
            )  # fmt: skip
        scale = min(box.width() / frame.bounds.width(), box.height() / frame.bounds.height())
        middle = frame.bounds.center()
        to_screen = QTransform()
        to_screen.translate(box.center().x(), box.center().y())
        to_screen.scale(scale, scale)
        to_screen.translate(-middle.x(), -middle.y())
        self._drawn.append((frame, to_screen))

        view, chosen = self.result.view, self.result.area
        focus = chosen if view == "country" else ""
        empty = mix(style.BG_PANEL, style.TEXT_DIM, 0.26)
        around = mix(style.BG_PANEL, style.TEXT_DIM, 0.10)
        border = QPen(QColor(style.BG_PANEL), 1)
        border.setCosmetic(True)
        p.save()
        p.setClipRect(area)
        if frame.place is not None:  # not on top of what the main map shows there
            p.setPen(QPen(QColor(style.BORDER), 1))
            p.setBrush(QColor(style.BG_PANEL))
            p.drawRect(box.adjusted(1, 1, -1, -1))
        p.setTransform(to_screen, True)
        p.setPen(border)
        tiny = []
        for key, path in frame.paths.items():
            row = self._rows.get(key)
            shape = atlas().regions.get(key) or atlas().lands[key]
            if view == "country":
                ours = shape.country == chosen
            else:
                ours = view == "world" or chosen in continents().get(key, "")
            p.setBrush(self._shade(row.total) if row and row.total else empty if ours else around)
            p.drawPath(path)
            size = path.boundingRect()
            if row and max(size.width(), size.height()) * scale < 6:
                tiny.append(row)
        p.restore()
        if frame.place is not None:
            return []
        missing = [row for key, row in self._rows.items() if key not in frame.paths]
        out = []
        for row in [*tiny, *missing]:
            at = position(row.key)
            if at is not None and row.total and not (focus and self._in_inset(row.key)):
                point = to_screen.map(QPointF(*frame.project(at[1], at[0])))
                if area.contains(point):
                    out.append((row, point))
        return out

    @staticmethod
    def _in_inset(key: str) -> bool:
        return key in {state for state, _box, _place in _US_INSETS}

    # --- labels ------------------------------------------------------------- #
    def _place_labels(
        self, fonts: list[QFont], area: QRectF, dots: list[tuple[Row, QPointF]]
    ) -> None:
        """Give every worked place its number, and states their code, wherever there's
        room: inside the outline, else beside it on the water."""
        self._labels = []
        taken = [
            (c.x() - r, c.y() - r, c.x() + r, c.y() + r)
            for c, r in ((spot.center, spot.radius + 1) for spot in self._spots)
        ]
        taken += [(at.x() - 5, at.y() - 5, at.x() + 5, at.y() + 5) for _row, at in dots]
        dotted = {row.key for row, _at in dots}
        homeless: list[tuple[Frame, QTransform, str, str, QRectF]] = []
        for frame, to_screen in self._drawn:
            if frame.place is not None:  # the main map's labels keep out of the insets
                box = to_screen.mapRect(frame.bounds)
                inset = (box.left(), box.top(), box.right(), box.bottom())
            for key, path in frame.paths.items():
                if key in dotted or not self._on_map(key):
                    continue
                code, value = self._texts(key)
                if not (code or value):
                    continue
                box = to_screen.mapRect(path.boundingRect())
                if not box.intersects(area):
                    continue
                if self._label_inside(frame, to_screen, key, code, value, fonts, taken):
                    continue
                if value and max(box.width(), box.height()) <= _BESIDE_MAX:
                    homeless.append((frame, to_screen, code, value, box))
            if frame.place is not None:
                taken.append(inset)
        main, main_to_screen = self._drawn[0]
        for row, at in dots:
            code, value = self._texts(row.key)
            box = QRectF(at.x() - 4, at.y() - 4, 8, 8)
            homeless.append((main, main_to_screen, code, value, box))
        for frame, to_screen, code, value, box in homeless:
            within = area if frame.place is None else to_screen.mapRect(frame.bounds)
            text = f"{code} {value}".strip()
            self._label_beside(frame, to_screen, text, box, within, fonts, taken)

    def _name_spots(self, font: QFont, area: QRectF) -> None:
        """Write each section or grid square's code next to its dot, or out on the water
        with a line to it."""
        taken: list[Box] = []
        for spot in self._spots:
            c, r = spot.center, spot.radius
            taken.append((c.x() - r, c.y() - r, c.x() + r, c.y() + r))
        for label in self._labels:
            wide, tall = _size(label.lines, label.font)
            x, y = label.center.x() - wide / 2, label.center.y() - tall / 2
            taken.append((x, y, x + wide, y + tall))
        for spot in self._spots:
            wide, tall = _size([spot.row.key], font)
            free = []
            for x, y in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                near = 0.75 if x and y else 1.0  # tuck in at the corners
                at = spot.center + QPointF(
                    x * (spot.radius * near + wide / 2 + 1), y * (spot.radius * near + tall / 2)
                )
                box = QRectF(at.x() - wide / 2, at.y() - tall / 2, wide, tall)
                edges = (box.left(), box.top(), box.right(), box.bottom())
                if self.rect().contains(box.toAlignedRect()) and not any(
                    _touch(edges, other) for other in taken
                ):
                    under = {self._area_at(QPointF(px, at.y())) for px in (*edges[::2], at.x())}
                    free.append((len(under), at, edges, under))
            if not free:
                frame, to_screen = self._drawn[0]
                c, r = spot.center, spot.radius
                dot = QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r)
                self._label_beside(frame, to_screen, spot.row.key, dot, area, [font], taken)
                continue
            kinds, at, edges, under = min(free, key=lambda f: f[0])  # best all on one colour
            row = self._rows.get(under.pop() or "") if kinds == 1 else None
            ink = ink_on(self._shade(row.total)) if row and row.total else QColor(style.TEXT)
            self._labels.append(_Label(at, [spot.row.key], font, ink, boxed=kinds > 1))
            taken.append(edges)

    def _on_map(self, key: str) -> bool:
        """Whether a place belongs to the continent or country being shown."""
        view, chosen = self.result.view, self.result.area
        if view == "country":
            shape = atlas().regions.get(key) or atlas().lands[key]
            return shape.country == chosen
        return view == "world" or chosen in continents().get(key, "")

    def _texts(self, key: str) -> tuple[str, str]:
        """(state code, value), either of which may be blank."""
        row = self._rows.get(key)
        value = self.result.areas.format(row.total) if row and row.total else ""
        return key.partition("-")[2] if key in atlas().regions else "", value

    def _label_inside(
        self, frame: Frame, to_screen: QTransform, key: str, code: str, value: str,
        fonts: list[QFont], taken: list[Box],
    ) -> bool:  # fmt: skip
        normal, small = fonts
        if code and value:
            stacked, line = [code, value], [f"{code} {value}"]
            tries = [
                (stacked, normal), (line, normal), (stacked, small), (line, small),
                ([value], normal), ([value], small),
            ]  # fmt: skip
        else:
            tries = [([code or value], normal), ([code or value], small)]
        interior = frame.interiors.get(key)
        if interior is None:
            rings = [
                [(pt.x(), pt.y()) for pt in ring] for ring in frame.paths[key].toSubpathPolygons()
            ]
            interior = frame.interiors[key] = Interior(rings)
        shape = atlas().regions.get(key) or atlas().lands[key]
        near = frame.project(shape.lon, shape.lat)
        back, _ok = to_screen.inverted()
        avoid = []
        for left, top, right, bottom in taken:
            box = back.mapRect(QRectF(left, top, right - left, bottom - top))
            avoid.append((box.left(), box.top(), box.right(), box.bottom()))
        scale = to_screen.m11()
        for lines, font in tries:
            wide, tall = _size(lines, font)
            found = interior.find(wide / scale, tall / scale, near, avoid)
            if found is not None:
                row = self._rows.get(key)
                ink = ink_on(self._shade(row.total)) if value else QColor(style.TEXT_DIM)
                self._labels.append(_Label(to_screen.map(QPointF(*found)), lines, font, ink))
                return True
        return False

    def _label_beside(
        self, frame: Frame, to_screen: QTransform, text: str, box: QRectF, area: QRectF,
        fonts: list[QFont], taken: list[Box],
    ) -> None:  # fmt: skip
        back, _ok = to_screen.inverted()
        for font in fonts:
            wide, tall = _size([text], font)
            for gap in _BESIDE_GAPS:
                dx, dy = (box.width() + wide) / 2 + 3 + gap, (box.height() + tall) / 2 + 2 + gap
                for x, y in _DIRECTIONS:
                    at = box.center() + QPointF(x * dx, y * dy)
                    spot = QRectF(at.x() - wide / 2, at.y() - tall / 2, wide, tall)
                    edges = (spot.left(), spot.top(), spot.right(), spot.bottom())
                    if not area.contains(spot) or any(_touch(edges, other) for other in taken):
                        continue
                    if self._on_land(frame, back, spot):
                        continue  # it would look like the neighbour's number
                    apart = gap > 0 or max(box.width(), box.height()) > 16
                    line = (_edge_towards(spot, box.center()), box.center()) if apart else None
                    self._labels.append(_Label(at, [text], font, QColor(style.TEXT), line))
                    taken.append(edges)
                    return

    @staticmethod
    def _on_land(frame: Frame, back: QTransform, spot: QRectF) -> bool:
        points = [spot.topLeft(), spot.topRight(), spot.bottomLeft(), spot.bottomRight()]
        middle = spot.center()
        points += [middle, QPointF(middle.x(), spot.top()), QPointF(middle.x(), spot.bottom())]
        mapped = [back.map(point) for point in points]
        around = back.mapRect(spot)
        return any(
            path.contains(point)
            for path in frame.paths.values()
            if path.boundingRect().intersects(around)
            for point in mapped
        )

    @staticmethod
    def _paint_label(p: QPainter, label: _Label) -> None:
        if label.boxed:
            wide, tall = _size(label.lines, label.font)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(style.BG_PANEL))
            corner = label.center - QPointF(wide / 2, tall / 2)
            p.drawRoundedRect(QRectF(corner.x(), corner.y(), wide, tall), 2, 2)
        p.setFont(label.font)
        p.setPen(label.ink)
        line = QFontMetrics(label.font).height()
        at = label.center
        box = QRectF(at.x() - 80, at.y() - len(label.lines) * line / 2, 160, line)
        for text in label.lines:
            p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)
            box.translate(0, line)

    @staticmethod
    def _dot(p: QPainter, at: QPointF, radius: float, color: QColor) -> None:
        p.setPen(QPen(QColor(style.BG_PANEL), 1.5))
        p.setBrush(color)
        p.drawEllipse(at, radius, radius)

    def _place_spots(self, fm: QFontMetrics, area: QRectF) -> None:
        """Work out where the sections or grid squares go, biggest first. A dot is made
        big enough for its number unless that would cover its neighbours."""
        rows = [row for row in self.result.spots.rows if row.total]
        if not rows or not self._drawn:
            return
        peak = max(row.total for row in rows)
        for row in sorted(rows, key=lambda r: -r.total):  # small ones on top
            at = position(row.key)
            if at is None:
                continue
            point = self._on_screen(at[1], at[0])
            if not area.contains(point):
                continue
            radius = max(_SPOT_MIN, _SPOT_MAX * math.sqrt(row.total / peak))
            self._spots.append(_Spot(point, radius, row, "spot"))
        for spot in self._spots:
            text = self.result.spots.format(spot.row.total)
            needed = max(
                spot.radius, math.hypot(fm.horizontalAdvance(text), fm.capHeight()) / 2 + 2
            )
            clear = all(
                math.dist((spot.center.x(), spot.center.y()), (other.center.x(), other.center.y()))
                >= needed + other.radius * 0.5
                for other in self._spots
                if other is not spot
            )
            if clear:
                spot.radius, spot.text = needed, text

    def _on_screen(self, lon: float, lat: float) -> QPointF:
        """Where a position is drawn: in an inset, if it's in one."""
        for frame, to_screen in self._drawn[1:]:
            point = QPointF(*frame.project(lon, lat))
            if frame.bounds.contains(point):
                return to_screen.map(point)
        frame, to_screen = self._drawn[0]
        return to_screen.map(QPointF(*frame.project(lon, lat)))

    def _paint_spots(self, p: QPainter, small: QFont) -> None:
        color = series_color(1)
        color.setAlpha(215)
        for spot in self._spots:
            if spot.dim == "spot":
                self._dot(p, spot.center, spot.radius, color)
        p.setFont(small)
        for spot in self._spots:  # after all the dots, so none covers a number
            if spot.dim == "spot" and spot.text:
                p.setPen(ink_on(color))
                box = QRectF(spot.center.x() - 30, spot.center.y() - 15, 60, 30)
                p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), spot.text)

    def _paint_legend(self, p: QPainter, room: QRectF, line: int) -> None:
        r, fm = self.result, p.fontMetrics()
        y, x = room.bottom() - line, room.left()
        text = QColor(style.TEXT_DIM)
        fmt = r.areas.format
        for start in self._steps:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._shade(start))
            p.drawRoundedRect(QRectF(x, y + (line - 11) / 2, 11, 11), 2, 2)
            label = fmt(start) + ("+" if len(self._steps) > 1 else "")
            p.setPen(text)
            p.drawText(QPointF(x + 16, y + fm.ascent()), label)
            x += 16 + fm.horizontalAdvance(label) + 12
        if any(row.total for row in r.spots.rows):
            self._dot(p, QPointF(x + 6, y + line / 2), 5, series_color(1))
            grid = r.spots.rows[0].key[-1:].isdigit()
            label = "Grid square" if grid else "ARRL section, where a state has several"
            p.setPen(text)
            p.drawText(QPointF(x + 16, y + fm.ascent()), label)
            x += 16 + fm.horizontalAdvance(label) + 12
        note = ""
        if r.areas.total is not None and not r.message:
            note = f"{r.area_name}: {fmt(r.areas.total)} {r.areas.measure.label}"
            if r.unplaced:
                plural = "" if r.unplaced == 1 else "s"
                note += f" · {r.unplaced:,} QSO{plural} not shown ({r.unplaced_why})"
        note = fm.elidedText(note, Qt.TextElideMode.ElideRight, int(max(0, room.right() - x)))
        p.setPen(text)
        flags = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        p.drawText(QRectF(x, y, room.right() - x, line), int(flags), note)

    # ------------------------------------------------------------------ #
    # mouse
    # ------------------------------------------------------------------ #
    def place_at(self, pos: QPointF) -> tuple[str, str, Row | None] | None:
        """(dimension, value, its row) under the pointer."""
        for spot in reversed(self._spots):
            gap = spot.center - pos
            if math.hypot(gap.x(), gap.y()) <= max(spot.radius, 7.0):
                rows = self._spot_rows if spot.dim == "spot" else self._rows
                return spot.dim, spot.row.key, rows.get(spot.row.key, spot.row)
        key = self._area_at(pos)
        return (self._dim, key, self._rows.get(key)) if key is not None else None

    def _area_at(self, pos: QPointF) -> str | None:
        for frame, to_screen in reversed(self._drawn):
            back, ok = to_screen.inverted()
            if not ok:
                continue
            point = back.map(pos)
            for key, path in frame.paths.items():
                if path.boundingRect().contains(point) and path.contains(point):
                    return key
        return None

    def opens(self, key: str) -> str:
        """The country whose map a click on ``key`` opens, or "" on that map already."""
        if self.result.view == "country" or self.on_open is None:
            return ""
        return country_of(key)

    def tip(self, key: str, row: Row | None, spot: bool = False) -> str:
        r = self.result.spots if spot else self.result.areas
        head = f"<b>{esc(name_of(key))}</b>"
        country = "" if spot else self.opens(key)
        hint = f"<br><i>Click for the map of {esc(name_of(country))}</i>" if country else ""
        if row is None:
            return f"{head}<br>None worked{hint}"
        lines = [head, f"{r.measure.label}: <b>{r.format(row.total)}</b>"]
        if r.split:
            parts = [(v, c) for v, c in zip(row.values, r.columns, strict=True) if v]
            parts.sort(key=lambda vc: -vc[0])
            lines += [f"{esc(c.long)}: {r.format(v)}" for v, c in parts[:10]]
            if len(parts) > 10:
                lines.append(f"and {len(parts) - 10} more")
        return "<br>".join(lines) + hint

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        found = self.place_at(event.position())
        live = found is not None and (bool(self.opens(found[1])) or self._pickable(found))
        self.setCursor(Qt.CursorShape.PointingHandCursor if live else Qt.CursorShape.ArrowCursor)
        if found is None:
            QToolTip.hideText()
            return
        dim, key, row = found
        QToolTip.showText(event.globalPosition().toPoint(), self.tip(key, row, dim == "spot"), self)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        double, self._double = self._double, False
        if event.button() == Qt.MouseButton.LeftButton and not double:
            self.click(event.position())

    def mouseDoubleClickEvent(self, _event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        # The first click has already acted, and may have brought up another map: what's
        # under the pointer now isn't what was double-clicked.
        self._double = True

    def click(self, pos: QPointF) -> None:
        found = self.place_at(pos)
        if found is None:
            return
        dim, key, row = found
        country = self.opens(key)
        if country:
            QToolTip.hideText()  # it's about the map we're leaving
            self.on_open(country)
        elif self._pickable(found):
            self.on_pick(dim, key)

    def _pickable(self, found: tuple[str, str, Row | None]) -> bool:
        """Worked, or a part of the country shown where nobody was."""
        dim, key, row = found
        return self.on_pick is not None and (
            row is not None or (dim == "unit" and self._on_map(key))
        )


class MapPanel(QWidget):
    """The map, under its World / Continent / Country switch."""

    def __init__(self, book: ColorBook, *, selectable: bool = True) -> None:
        super().__init__()
        self.canvas = MapCanvas()
        self.details = MapDetails(book)
        self.details.hide()
        self.details.on_close = lambda: self._select(None)
        self.details.on_filter = self._filter
        #: Set by the panel: details(dimension, value) works them out as of now…
        self.ask: Callable[[str, str], PlaceDetails] | None = None
        #: …on_filter(dimension, value) switches the dashboard's filter on or off, and
        #: is_filtered says which it is.
        self.on_filter: Callable[[str, str], None] | None = None
        self.is_filtered: Callable[[str, str], bool] = lambda _dim, _key: False
        if selectable:
            self.canvas.on_pick = self._picked
        #: Called with (map_view, map_area) when the user picks another map.
        self.on_choose: Callable[[str, str], None] | None = None
        if selectable:
            self.canvas.on_open = lambda country: self._choose("country", country)
        self._buttons: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        bar = QHBoxLayout()
        bar.setContentsMargins(8, 2, 8, 2)
        bar.setSpacing(4)
        for view, label in MAP_VIEWS.items():
            button = QPushButton(label)
            button.setCheckable(True)
            button.clicked.connect(lambda _c=False, v=view: self._choose(v, ""))
            group.addButton(button)
            self._buttons[view] = button
            bar.addWidget(button)
        self._area = QComboBox()
        self._area.setAccessibleName("Continent or country")
        self._area.setMaxVisibleItems(20)
        self._area.setMinimumContentsLength(26)  # what it would like…
        self._area.setMinimumWidth(60)  # …and what it will put up with
        self._area.activated.connect(self._area_picked)
        bar.addWidget(self._area)
        bar.addStretch(1)
        self._bar = QWidget()
        self._bar.setLayout(bar)
        self._bar.setVisible(selectable)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._bar)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.details)
        self._listed: list = []
        self._view = "world"

    # --- one place's details ------------------------------------------------- #
    def _picked(self, dim: str, key: str) -> None:
        self._select(None if self.canvas.selected == (dim, key) else (dim, key))
        if self.canvas.selected is not None:
            QTimer.singleShot(0, self._reveal_details)  # once the panel has grown

    def _reveal_details(self) -> None:
        around = self.parentWidget()
        while around is not None and not isinstance(around, QScrollArea):
            around = around.parentWidget()
        if around is not None and self.details.isVisible():
            around.ensureWidgetVisible(self.details, 0, 8)

    def _select(self, place: tuple[str, str] | None) -> None:
        self.canvas.selected = place
        self._show_details()
        self.canvas.update()

    def _show_details(self) -> None:
        place = self.canvas.selected
        if place is not None and self.ask is not None:
            self.details.set_data(self.ask(*place), self.is_filtered(*place))
        self.details.setVisible(place is not None and self.ask is not None)
        self.canvas.setMinimumHeight(80 if self.details.isHidden() else _MAP_WITH_DETAILS)

    def _filter(self) -> None:
        if self.canvas.selected is not None and self.on_filter is not None:
            self.on_filter(*self.canvas.selected)

    def restyle(self) -> None:
        self.details.restyle()
        # Room for a handful of operators, whatever the font size.
        self.details.setFixedHeight(min(300, 11 * (style.active_font()[1] + 6)))
        self._bar.setStyleSheet(
            f"QWidget {{ background: {style.BG_PANEL}; }}"
            f"QPushButton {{ background: {style.BG_INPUT}; color: {style.TEXT_DIM};"
            f" border: 1px solid {style.BORDER}; border-radius: 5px; padding: 4px 12px; }}"
            f"QPushButton:hover {{ color: {style.TEXT}; }}"
            f"QPushButton:checked {{ background: {style.ACCENT}; color: {style.ON_ACCENT};"
            f" border-color: {style.ACCENT}; }}"
        )

    def set_data(self, spec: PanelSpec, result: MapResult, data: Dataset) -> None:
        if (result.view, result.area) != (self.canvas.result.view, self.canvas.result.area):
            self.canvas.selected = None  # it was on the map we've left
        self._view = spec.map_view
        self._buttons[spec.map_view].setChecked(True)
        self._area.setVisible(spec.map_view != "world")
        if self._bar.isVisibleTo(self) and not self._area.view().isVisible():
            self._fill_areas(spec, data)
        self.canvas.set_data(result)
        self._show_details()

    def _fill_areas(self, spec: PanelSpec, data: Dataset) -> None:
        items = area_items(data, spec.map_view)
        if items != self._listed:
            self._listed = items
            fill_areas(self._area, items)
        self._area.setCurrentIndex(max(0, self._area.findData(spec.map_area)))

    def _choose(self, view: str, area: str) -> None:
        if self.on_choose is not None:
            self.on_choose(view, area)

    def _area_picked(self, index: int) -> None:
        self._choose(self._view, self._area.itemData(index) or "")


def area_items(data: Dataset, view: str) -> list[tuple[str, str]]:
    """``(code, label)`` for the continent or country list: the busiest, then those
    worked, then the rest."""
    choices = area_choices(data, view)
    if not choices:
        return []
    first = f"Most worked ({choices[0][1]})" if choices[0][2] else "Most worked"
    return [("", first)] + [
        (code, f"{name}  ({count:,})" if count else name) for code, name, count in choices
    ]


def fill_areas(combo: QComboBox, items: list[tuple[str, str]]) -> None:
    combo.clear()
    for code, label in items:
        combo.addItem(label, code)


__all__ = ["MapCanvas", "MapPanel", "area_items", "fill_areas", "frames"]
