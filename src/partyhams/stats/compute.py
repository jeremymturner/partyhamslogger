"""Work out one panel: filter the log, group it, split it, measure each cell.

**Hourly rates.** "QSOs per hour" needs an honest number of hours. Along a
timeline it's the length of the step (100 QSOs in 30 minutes is 200/h). Otherwise
it's *time on the air*: the time between QSOs, leaving out breaks longer than
:data:`BREAK_S`. For who / band / mode that is their own time on the air, so an
operator isn't marked down for the hours they slept. What was worked (section,
country…) has no "time on the air" of its own, so it shares its operator's or the
whole log's, and the parts then add up to the whole.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from partyhams.stats.data import DAY, DAY_S, HOUR, TIME, Dataset, day_label, natural_key
from partyhams.stats.views import MEASURES, SPLIT_MEASURES, WINDOWS, Measure, PanelSpec

BREAK_S = 30 * 60  # a longer gap between QSOs is time off the air
_MIN_STRETCH_S = 60  # so two QSOs in the same second aren't an infinite rate
MAX_BUCKETS = 500  # longer steps are used rather than draw more than this
_AUTO_BUCKETS = 48  # automatic steps aim for no more than this many
_AUTO_STEPS_MIN = (5, 10, 15, 30, 60, 120, 240, 1440)
MAX_COLUMNS = 60  # of a table or heat map split by something with many values
MAX_SERIES = 8  # colours a chart can tell apart
OTHER = "@other"


@dataclass(frozen=True)
class Column:
    key: object
    label: str
    long: str = ""  # spelled out, for tooltips and exports
    measure: Measure = MEASURES["qsos"]
    percent: bool = False


@dataclass
class Row:
    key: object
    label: str
    long: str
    values: list[float | None]
    total: float | None
    partial: bool = False  # a time step that isn't complete


@dataclass
class Result:
    measure: Measure = MEASURES["qsos"]
    columns: list[Column] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)
    totals: list[float | None] = field(default_factory=list)  # per column
    total: float | None = None
    split: bool = False  # more than the single "everything" column
    several: bool = False  # a column per measure, so there is no total column
    ordered: bool = False  # rows are in time order
    stackable: bool = False
    percent: bool = False
    matched: int = 0  # rows before the limit
    bucket_s: int = 0
    group_label: str = ""
    split_label: str = ""
    #: Why there's nothing to show; "" when there is.
    message: str = ""

    def format(self, value: float | None, column: Column | None = None) -> str:
        measure = column.measure if column is not None else self.measure
        percent = column.percent if column is not None else self.percent
        return format_value(value, measure, percent)


def format_value(value: float | None, measure: Measure, percent: bool = False) -> str:
    if value is None:
        return "–"
    if percent:
        return f"{value:.0f}%" if value == 0 or value >= 9.95 else f"{value:.1f}%"
    # Past 100, a decimal place is noise.
    decimals = 0 if abs(value) >= 100 else measure.decimals
    return f"{value:,.{decimals}f}"


def on_air_hours(times: list[float]) -> float:
    """Time on the air covering ``times`` (ascending epoch seconds), in hours.

    Each stretch without a :data:`BREAK_S` gap counts from its first QSO to its last,
    plus one average gap for the first QSO, which took time to work too. A QSO
    with nothing within half an hour of it counts as half an hour.
    """
    if not times:
        return 0.0
    total, start, count = 0.0, times[0], 1

    def stretch(first: float, last: float, n: int) -> float:
        if n == 1:
            return BREAK_S
        return max((last - first) * n / (n - 1), _MIN_STRETCH_S)

    previous = times[0]
    for t in times[1:]:
        if t - previous > BREAK_S:
            total += stretch(start, previous, count)
            start, count = t, 0
        count += 1
        previous = t
    return (total + stretch(start, previous, count)) / 3600


def window_range(window: str, now: float) -> tuple[float, float]:
    """``(start, end)`` of a time range, in epoch seconds; end is exclusive."""
    if window == "today":
        return now // DAY_S * DAY_S, math.inf
    seconds = WINDOWS.get(window, ("", None))[1]
    return (now - seconds, math.inf) if seconds else (-math.inf, math.inf)


def problem(data: Dataset, spec: PanelSpec) -> str:
    """Why ``spec`` can't be worked out for this log, or ""."""
    for dim_id in (spec.group, spec.split, *spec.filters):
        if dim_id and dim_id != SPLIT_MEASURES and not data.has_dimension(dim_id):
            return f"This contest has no “{data.dimension(dim_id).label}”."
    if spec.split and spec.split == spec.group:
        return "Pick two different things to group and split by."
    if TIME in spec.filters:
        return "Use the time range instead of filtering by time."
    if spec.chart in ("bars", "line") and spec.split in (TIME, HOUR):
        return "Splitting by time needs a heat map or a table."
    if spec.chart == "map" and spec.split == TIME:
        return "Splitting by time needs a heat map or a table."
    if spec.split == SPLIT_MEASURES:
        if spec.chart != "table":
            return "Several measures at once need a table."
        return ""
    if spec.measure == "hours":
        for dim_id in (spec.group, spec.split):
            if dim_id and not data.dimension(dim_id).activity:
                label = data.dimension(dim_id).label
                return f"Hours on the air can't be counted by “{label}”."
    return ""


def compute(
    data: Dataset,
    spec: PanelSpec,
    *,
    now: float,
    window: str = "all",
    filters: dict[str, list] | None = None,
) -> Result:
    """Answer ``spec`` for the log as of ``now``. ``window`` and ``filters`` come from
    the dashboard: the panel's own range wins, and both sets of filters apply."""
    message = problem(data, spec)
    if message:
        return Result(measure=MEASURES[spec.measure], message=message)
    window = spec.window or window or "all"
    if spec.split == SPLIT_MEASURES:
        return _several_measures(data, spec, now, window, filters)
    start, end = window_range(window, now)
    return _Query(data, spec, now, window, start, end, _merge(spec.filters, filters)).run()


def previous_totals(
    data: Dataset,
    spec: PanelSpec,
    *,
    now: float,
    window: str = "all",
    filters: dict[str, list] | None = None,
) -> dict[object, float | None]:
    """Row totals for the equally long time range just before this one, so "last hour"
    can be compared with the hour before. Empty when there's nothing to compare."""
    window = spec.window or window or "all"
    seconds = WINDOWS.get(window, ("", None))[1]
    if not seconds or not data.times or problem(data, spec) or spec.split == SPLIT_MEASURES:
        return {}
    start = now - 2 * seconds
    if data.times[0] > start:
        return {}  # the log doesn't go back that far
    query = _Query(
        data, spec.copy(split="", limit=0, show_as="value"), now - seconds, window,
        start, now - seconds, _merge(spec.filters, filters),
    )  # fmt: skip
    return {row.key: row.total for row in query.run().rows}


def _merge(ours: dict[str, list], theirs: dict[str, list] | None) -> dict[str, frozenset]:
    out = {k: frozenset(v) for k, v in ours.items() if v}
    for dim_id, values in (theirs or {}).items():
        if values:
            out[dim_id] = out[dim_id] & frozenset(values) if dim_id in out else frozenset(values)
    return out


class _Query:
    def __init__(
        self, data: Dataset, spec: PanelSpec, now: float, window: str,
        start: float, end: float, filters: dict[str, frozenset],
    ) -> None:  # fmt: skip
        self.data, self.spec, self.now, self.window = data, spec, now, window
        self.measure = MEASURES[spec.measure]
        activity = {k: v for k, v in filters.items() if data.dimension(k).activity}
        worked = {k: v for k, v in filters.items() if k not in activity}
        self.start, self.end = start, end
        self.bucket_s = 0
        if TIME in (spec.group, spec.split) and start != -math.inf:
            # Begin on a step boundary, so the first step is a whole one and its rate is
            # right, rather than the last few seconds of a step that began earlier.
            self.bucket_s = self._step_for(min(end, now) - start)
            self.start = start // self.bucket_s * self.bucket_s
        #: Everything done on the air by the operators / bands / modes in question…
        self.base = self._base(activity)
        #: …and the QSOs being counted. Filtering by section doesn't shorten the hours.
        self.picked = self._matching(self.base, worked)

    def _base(self, filters: dict[str, frozenset]):
        # Panels on a dashboard mostly share a range and filters, so share the answer.
        if self.data.cache.get("base_now") != self.now:
            self.data.cache["base_now"], self.data.cache["base"] = self.now, {}
        shared = self.data.cache["base"]
        key = (self.start, self.end, frozenset(filters.items()))
        if key not in shared:
            times = self.data.times
            # The columns are in time order, so a range is a slice.
            low, high = bisect_left(times, self.start), bisect_left(times, self.end)
            shared[key] = self._matching(range(low, high), filters)
        return shared[key]

    def _matching(self, indexes, filters: dict[str, frozenset]):
        for dim_id, wanted in filters.items():
            column = self.data.column(dim_id)
            indexes = [i for i in indexes if column[i] in wanted]
        return indexes

    # ------------------------------------------------------------------ #
    def run(self) -> Result:
        spec, data = self.spec, self.data
        result = Result(measure=self.measure)
        result.group_label = data.dimension(spec.group).label if spec.group else ""
        result.split_label = data.dimension(spec.split).label if spec.split else ""
        # A single big number can be 0; anything laid out over groups needs some QSOs.
        laid_out = bool(spec.group) or spec.split in (TIME, HOUR, DAY)
        if not self.picked and (spec.chart != "number" or laid_out):
            result.message = self._empty_message()
            return result
        if TIME in (spec.group, spec.split):
            if not self.bucket_s:
                first, last = self._span()
                self.bucket_s = self._step_for(last - first)
            result.bucket_s = self.bucket_s
        row_of, col_of = self._keys(spec.group), self._keys(spec.split)

        cols = self._ordered_keys(spec.split, col_of)
        if spec.split and spec.chart in ("bars", "line") and len(cols) > MAX_SERIES:
            keep = self._biggest(col_of, MAX_SERIES - 1)
            cols = [c for c in cols if c in keep] + [OTHER]
            col_of = _folded(col_of, keep)
        elif len(cols) > MAX_COLUMNS and spec.split not in (TIME, HOUR, DAY):
            keep = self._biggest(col_of, MAX_COLUMNS - 1)
            cols = [c for c in cols if c in keep] + [OTHER]
            col_of = _folded(col_of, keep)
        rows = self._ordered_keys(spec.group, row_of)

        cells: dict[tuple, list[int]] = {}
        by_row: dict[object, list[int]] = {}
        by_col: dict[object, list[int]] = {}
        for i in self.picked:
            r, c = row_of(i), col_of(i)
            cells.setdefault((r, c), []).append(i)
            by_row.setdefault(r, []).append(i)
            by_col.setdefault(c, []).append(i)
        hours = self._hours(row_of, col_of)

        percent = spec.show_as in ("percent", "share") and self.measure.additive
        running = spec.show_as == "running" and self.measure.additive and spec.group in (TIME, DAY)
        fixed = TIME in (spec.group, spec.split)  # rate over steps of one length adds up
        result.stackable = self.measure.additive or (
            self.measure.id in ("rate", "points_rate") and fixed
        )
        result.percent = percent
        result.ordered = bool(spec.group) and data.dimension(spec.group).ordered
        result.split = bool(spec.split)
        result.columns = [
            Column(c, *self._labels(spec.split, c), measure=self.measure, percent=percent)
            for c in cols
        ]
        grand = self._measure(self.picked, hours(None, None))
        for r in rows:
            values = [
                None if self._outside_log(r, c) else self._cell(cells.get((r, c)), hours(r, c))
                for c in cols
            ]
            total = self._cell(by_row.get(r), hours(r, None))
            result.rows.append(
                Row(r, *self._labels(spec.group, r), values, total, self._partial(r))
            )
        result.totals = [self._cell(by_col.get(c), hours(None, c)) for c in cols]
        result.total = grand
        self._sort(result)
        if percent:
            _to_percent(result, within_row=spec.show_as == "share" and bool(spec.split))
        elif running:
            _to_running(result)
        result.matched = len(result.rows)
        if spec.limit and spec.group and not result.ordered:
            result.rows = result.rows[: spec.limit]
        return result

    def _empty_message(self) -> str:
        if not self.data.qsos:
            return "No QSOs in this log yet."
        if self.base:
            return "No QSOs match the filters."
        label = WINDOWS.get(self.window, WINDOWS["all"])[0]
        return "No QSOs match." if self.window == "all" else f"No QSOs: {label.lower()}."

    # ------------------------------------------------------------------ #
    # time steps
    # ------------------------------------------------------------------ #
    def _span(self) -> tuple[float, float]:
        """The stretch a timeline covers: the whole of a "last N hours" range, quiet
        spells included, or a log's first QSO to its last."""
        first, last = self.data.times[self.picked[0]], self.data.times[self.picked[-1]]
        if self.window == "all":
            return first, last
        # A clock running ahead on another station can put a QSO after "now".
        return self.start, max(last, min(self.end, self.now) - 1)

    def _step_for(self, length: float) -> int:
        """The time step for ``length`` seconds: the one asked for, unless it's longer
        than a "last N hours" range or would make too many steps to draw."""
        steps = [m * 60 for m in _AUTO_STEPS_MIN]
        wanted = self.spec.bucket * 60
        if wanted and (self.window == "all" or wanted <= length):
            steps, most = [s for s in steps if s >= wanted], MAX_BUCKETS - 2
        else:
            most = _AUTO_BUCKETS
        fits = next((s for s in steps if length / s <= most), None)
        return fits or DAY_S * max(1, math.ceil(length / DAY_S / (MAX_BUCKETS - 2)))

    def _partial(self, key) -> bool:
        """The step "now" falls in: still filling up, or where a finished log stopped."""
        return self.spec.group == TIME and key <= self.now < key + self.bucket_s

    def _outside_log(self, row, col) -> bool:
        """Comparing days hour by hour: an hour before the first QSO, or after the last,
        wasn't worked at all, which isn't the same as working nobody in it."""
        if {self.spec.group, self.spec.split} != {HOUR, DAY}:
            return False
        day, hour = (col, row) if self.spec.group == HOUR else (row, col)
        start = day + hour * 3600
        times = self.data.times
        return start + 3600 <= times[self.picked[0]] or start > times[self.picked[-1]]

    def _keys(self, dim_id: str):
        """A function from a QSO's index to its key in ``dim_id``."""
        if not dim_id:
            return lambda i: None
        if dim_id == TIME:
            times, step = self.data.times, self.bucket_s
            return lambda i: int(times[i] // step * step)
        return self.data.column(dim_id).__getitem__

    def _ordered_keys(self, dim_id: str, key_of) -> list:
        if not dim_id:
            return [None]
        if dim_id == HOUR:
            return list(range(24))
        if dim_id == TIME:
            first, last = self._span()
            step = self.bucket_s
            return list(range(int(first // step * step), int(last // step * step) + 1, step))
        return sorted({key_of(i) for i in self.picked}, key=lambda k: natural_key(dim_id, k))

    def _biggest(self, key_of, count: int) -> set:
        sizes: dict[object, int] = {}
        for i in self.picked:
            sizes[key_of(i)] = sizes.get(key_of(i), 0) + 1
        return set(sorted(sizes, key=lambda k: (-sizes[k], str(k)))[:count])

    def _labels(self, dim_id: str, key) -> tuple[str, str]:
        """A short label, and one that stands on its own."""
        if not dim_id:
            return "All", "All"
        if key == OTHER:
            return "Other", "Other"
        if dim_id != TIME:
            label = self.data.label(dim_id, key)
            return label, label
        if self.bucket_s >= DAY_S:
            label, end = day_label(key), day_label(key + self.bucket_s - DAY_S)
            return label, label if self.bucket_s == DAY_S else f"{label} – {end}"
        start = datetime.fromtimestamp(key, UTC)
        end = datetime.fromtimestamp(key + self.bucket_s, UTC)
        return f"{start:%H:%M}", f"{day_label(key)} {start:%H:%M}–{end:%H:%M}Z"

    # ------------------------------------------------------------------ #
    # measuring
    # ------------------------------------------------------------------ #
    def _hours(self, row_of, col_of):
        """A function giving the hours behind a cell (None = the whole row / column)."""
        if self.measure.id not in ("rate", "points_rate", "hours"):
            return lambda r, c: 0.0
        spec, data, step = self.spec, self.data, self.bucket_s / 3600
        own_row = bool(spec.group) and data.dimension(spec.group).activity
        own_col = bool(spec.split) and data.dimension(spec.split).activity
        fixed_row = spec.group == TIME and self.measure.id != "hours"
        fixed_col = spec.split == TIME and self.measure.id != "hours"
        groups: dict[tuple, list[float]] = {}
        for i in self.base:
            r = row_of(i) if own_row else None
            c = col_of(i) if own_col else None
            for key in {(r, c), (r, None), (None, c), (None, None)}:
                groups.setdefault(key, []).append(data.times[i])
        known: dict[tuple, float] = {}

        def hours(r, c) -> float:
            if (fixed_row and r is not None) or (fixed_col and c is not None):
                return step
            key = (r if own_row else None, c if own_col else None)
            if key not in known:
                value = on_air_hours(groups.get(key, []))
                in_step = (spec.group == TIME and r is not None) or (
                    spec.split == TIME and c is not None
                )
                known[key] = min(value, step) if in_step else value
            return known[key]

        return hours

    def _cell(self, indexes: list[int] | None, hours: float) -> float | None:
        if indexes:
            return self._measure(indexes, hours)
        # Nothing worked is a true zero for a count, but has no average.
        return None if self.measure.id == "points_avg" else 0.0

    def _measure(self, indexes: Iterable[int], hours: float) -> float | None:
        data, kind = self.data, self.measure.id
        count = len(indexes)  # type: ignore[arg-type]
        if kind == "qsos":
            return float(count)
        if kind == "rate":
            return count / hours if hours else 0.0
        if kind == "hours":
            return hours
        if kind == "mults":
            return float(sum(data.new_mults[i] for i in indexes))
        if kind == "dupes":
            return float(sum(data.dupes[i] for i in indexes))
        if kind == "calls":
            calls = data.column("call")
            return float(len({calls[i] for i in indexes}))
        points = float(sum(data.points[i] for i in indexes))
        if kind == "points_rate":
            return points / hours if hours else 0.0
        if kind == "points_avg":
            return points / count if count else None
        return points

    def _sort(self, result: Result) -> None:
        sort, group, chart = self.spec.sort, self.spec.group, self.spec.chart
        # A table can be sorted by value and then drawn: a time axis still runs in order.
        in_order = (group == TIME and chart != "table") or (chart == "line" and result.ordered)
        if in_order:
            sort = "name"
        elif sort == "auto":
            sort = "name" if result.ordered else "value"
        _sort_rows(result, sort, self.spec.sort_column)


def _folded(key_of, keep: set):
    return lambda i: k if (k := key_of(i)) in keep else OTHER


def _sort_rows(result: Result, sort: str, column: str) -> None:
    """Rows arrive in natural order; ties keep it."""
    if sort == "name":
        return
    if sort == "name_desc":
        result.rows.reverse()
        return
    at = next((n for n, c in enumerate(result.columns) if column and str(c.key) == column), None)

    def value(row: Row) -> float:
        got = row.total if at is None else row.values[at]
        return -math.inf if got is None else got

    result.rows.sort(key=value, reverse=sort == "value")


def _to_percent(result: Result, within_row: bool) -> None:
    whole = result.total or 0

    def share(value: float | None, of: float | None) -> float | None:
        return 100 * value / of if value is not None and of else 0.0

    for row in result.rows:
        base = row.total if within_row else whole
        row.values = [share(v, base) for v in row.values]
        row.total = share(row.total, base)
    result.totals = [share(v, whole) for v in result.totals]
    result.total = share(whole, whole)


def _to_running(result: Result) -> None:
    sums, total = [0.0] * len(result.columns), 0.0
    in_time_order = sorted(result.rows, key=lambda r: r.key)
    for row in in_time_order:
        sums = [a + (b or 0) for a, b in zip(sums, row.values, strict=True)]
        total += row.total or 0
        row.values, row.total = list(sums), total


def _several_measures(
    data: Dataset, spec: PanelSpec, now: float, window: str, filters: dict[str, list] | None
) -> Result:
    """A table with one column per measure."""
    out = Result(split=True, several=True)
    by_key: dict[object, Row] = {}
    for n, measure_id in enumerate(spec.columns):
        measure = MEASURES[measure_id]
        out.columns.append(Column(measure_id, measure.short, measure.label, measure=measure))
        one = spec.copy(
            measure=measure_id, split="", limit=0, sort="name", show_as="value", chart="table"
        )
        part = compute(data, one, now=now, window=window, filters=filters)
        out.totals.append(part.total)
        out.group_label = part.group_label or out.group_label
        out.ordered, out.bucket_s = part.ordered, part.bucket_s
        if part.message and not problem(data, one):
            out.message = part.message  # no QSOs, rather than a measure that doesn't apply
            return out
        for row in part.rows:
            whole = by_key.setdefault(
                row.key,
                Row(row.key, row.label, row.long, [None] * len(spec.columns), None, row.partial),
            )
            whole.values[n] = row.total
    out.rows = sorted(
        by_key.values(), key=lambda r: natural_key(spec.group, r.key) if spec.group else ()
    )
    sort = spec.sort if spec.sort != "auto" else ("name" if out.ordered else "value")
    _sort_rows(out, sort, spec.sort_column or spec.columns[0])
    out.matched = len(out.rows)
    if spec.limit and not out.ordered:
        out.rows = out.rows[: spec.limit]
    return out


def to_csv_rows(result: Result) -> list[list[str]]:
    """The panel as plain rows, heading first, for the clipboard or a file."""
    show_total = not result.several

    def number(value: float | None, column: Column | None = None) -> str:
        if value is None:
            return ""
        measure = column.measure if column is not None else result.measure
        return f"{value:.{max(measure.decimals, 1 if result.percent else 0)}f}"

    unit = f"{result.measure.label}{' (%)' if result.percent else ''}"
    head = [result.group_label or "Everything"]
    if result.split:
        head += [c.long or c.label for c in result.columns]
    if show_total:
        head.append("Total" if result.split else unit)
    rows = [head]
    for row in result.rows:
        line = [row.long]
        if result.split:
            line += [number(v, c) for v, c in zip(row.values, result.columns, strict=True)]
        if show_total:
            line.append(number(row.total))
        rows.append(line)
    return rows
