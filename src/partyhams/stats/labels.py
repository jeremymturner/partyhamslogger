"""Finding room for a label inside an outline (pure geometry, Qt-free)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

Point = tuple[float, float]
Box = tuple[float, float, float, float]  # left, top, right, bottom

_ROWS = 48


class Interior:
    """An outline as rows of the stretches that lie inside it, which makes "does a box
    this size fit, and where?" quick to answer."""

    def __init__(self, rings: Iterable[Sequence[Point]]) -> None:
        rings = [ring for ring in rings if len(ring) >= 3]
        ys = [y for ring in rings for _x, y in ring]
        self.top, self.bottom = (min(ys), max(ys)) if ys else (0.0, 0.0)
        self.step = (self.bottom - self.top) / _ROWS or 1.0
        crossings: list[list[float]] = [[] for _ in range(_ROWS)]
        for ring in rings:
            x1, y1 = ring[-1]
            for x2, y2 in ring:
                low, high = (y1, y2) if y1 < y2 else (y2, y1)
                first = max(0, int((low - self.top) / self.step - 0.5))
                for row in range(first, _ROWS):
                    y = self._y(row)
                    if y >= high:
                        break
                    if y >= low:
                        crossings[row].append(x1 + (x2 - x1) * (y - y1) / (y2 - y1))
                x1, y1 = x2, y2
        self.rows = [
            list(zip(found[::2], found[1::2], strict=False)) for found in map(sorted, crossings)
        ]

        self.widest = max((b - a for row in self.rows for a, b in row), default=0.0)

    def _y(self, row: int) -> float:
        return self.top + (row + 0.5) * self.step

    def find(
        self, width: float, height: float, near: Point, avoid: Sequence[Box] = ()
    ) -> Point | None:
        """The centre of a ``width`` x ``height`` box inside the outline and clear of
        ``avoid``: the closest there is to ``near``. None if there isn't one."""
        if width > self.widest or height > self.bottom - self.top:
            return None
        best, best_gap = None, float("inf")
        deep = int(height / self.step) + 1  # rows a box this tall can touch
        for first in range(_ROWS - deep):
            open_ = self.rows[first]
            for row in range(first + 1, first + deep + 1):
                open_ = _overlap(open_, self.rows[row], width)
                if not open_:
                    break
            y = (self._y(first) + self._y(first + deep)) / 2
            for left, right in open_:
                x = _place(left, right, width, height, y, near[0], avoid)
                if x is not None:
                    gap = (x - near[0]) ** 2 + (y - near[1]) ** 2
                    if gap < best_gap:
                        best, best_gap = (x, y), gap
        return best


def _overlap(
    a: list[tuple[float, float]], b: list[tuple[float, float]], width: float
) -> list[tuple[float, float]]:
    out = []
    for left, right in a:
        for low, high in b:
            start, end = max(left, low), min(right, high)
            if end - start >= width:
                out.append((start, end))
    return out


def _place(
    left: float, right: float, width: float, height: float, y: float, near: float,
    avoid: Sequence[Box],
) -> float | None:  # fmt: skip
    """The x closest to ``near`` for a box between ``left`` and ``right``."""
    if right - left < width:
        return None
    low, high = left + width / 2, right - width / 2
    blocks = [
        (box[0] - width / 2, box[2] + width / 2)
        for box in avoid
        if box[1] < y + height / 2 and box[3] > y - height / 2
    ]
    wanted = [min(high, max(low, near)), *(x for block in blocks for x in block)]
    free = [x for x in wanted if low <= x <= high and not any(a < x < b for a, b in blocks)]
    return min(free, key=lambda x: abs(x - near), default=None)
