"""Work out a map panel: which map, and what each place on it is worth (Qt-free).

A map is two ordinary queries: one by the areas it shades (countries, or states and
provinces), one by finer spots within them (ARRL sections, grid squares). Both count
only QSOs with stations on the map.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

from partyhams.stats.compute import Result, compute, problem
from partyhams.stats.data import Dataset
from partyhams.stats.geo import CONTINENTS, DIVIDED, atlas
from partyhams.stats.views import MEASURES, PanelSpec

_NOWHERE = "@nowhere"  # matches no QSO


@dataclass
class MapResult:
    view: str = "world"
    area: str = ""  # the continent or country shown
    area_name: str = "World"
    areas: Result = field(default_factory=Result)
    spots: Result = field(default_factory=Result)
    unplaced: int = 0  # QSOs on this map we can't put anywhere on it
    unplaced_why: str = ""
    message: str = ""


def area_choices(data: Dataset, view: str) -> list[tuple[str, str, int]]:
    """``(code, name, QSOs)`` for the continents or countries to choose from, those in
    the log first, busiest first."""
    if view == "continent":
        names, worked = CONTINENTS, Counter(data.column("map_continent"))
    elif view == "country":
        names, worked = atlas().countries(), Counter(data.column("map_country"))
    else:
        return []
    rows = [(code, name, worked.get(code, 0)) for code, name in names.items()]
    return sorted(rows, key=lambda r: -r[2])


def chosen_area(data: Dataset, spec: PanelSpec) -> str:
    """The continent or country a panel shows: the one picked, or the busiest."""
    choices = area_choices(data, spec.map_view)
    codes = {code for code, _name, _count in choices}
    if spec.map_area in codes:
        return spec.map_area
    if not choices:
        return ""
    if choices[0][2]:
        return choices[0][0]
    return "NA" if spec.map_view == "continent" else "USA"


def area_name(view: str, area: str) -> str:
    if view == "continent":
        return CONTINENTS[area]
    return atlas().lands[area].name if view == "country" else "World"


def _by_area(spec: PanelSpec) -> PanelSpec:
    """The query behind a map: whatever the panel was grouped by doesn't matter."""
    group = "land" if spec.map_view == "world" else "unit"
    return spec.copy(group=group, sort="value", sort_column="", limit=0, bucket=0)


def map_problem(data: Dataset, spec: PanelSpec) -> str:
    """Why ``spec`` can't be shown as a map, or ""."""
    return problem(data, _by_area(spec))


def compute_map(
    data: Dataset,
    spec: PanelSpec,
    *,
    now: float,
    window: str = "all",
    filters: dict[str, list] | None = None,
) -> MapResult:
    area = chosen_area(data, spec)
    out = MapResult(view=spec.map_view, area=area, area_name=area_name(spec.map_view, area))
    on_map = {"continent": "map_continent", "country": "map_country"}.get(spec.map_view, "")
    everything = {k: list(v) for k, v in (filters or {}).items() if v}
    if on_map:
        already = everything.get(on_map)
        inside = already is None or area in already
        everything[on_map] = [area if inside else _NOWHERE]

    by_area = _by_area(spec)
    out.message = problem(data, by_area)
    if out.message:
        out.areas = Result(measure=MEASURES[spec.measure], message=out.message)
        return out
    asked = {"now": now, "window": window, "filters": everything}
    out.areas = compute(data, by_area, **asked)
    out.message = out.areas.message
    if spec.map_view == "country":
        out.spots = compute(data, by_area.copy(group="spot"), **asked)

    # Some can't be drawn: maritime mobiles, and Americans who sent no state.
    hidden = {""}
    if spec.map_view != "world":
        hidden |= set(DIVIDED)
        out.unplaced_why = "no state or province in the log"
    else:
        out.unplaced_why = "not in any country"
    if spec.map_view == "country":  # one with a grid square has a circle, state or not
        everything["spot"] = [""] if "spot" not in everything else [_NOWHERE]
    count = compute(data, by_area.copy(measure="qsos", split="", show_as="value"), **asked)
    out.unplaced = int(sum(row.total or 0 for row in count.rows if row.key in hidden))
    out.areas.rows = [row for row in out.areas.rows if row.key not in hidden]
    out.spots.rows = [row for row in out.spots.rows if row.key != ""]
    return out


@dataclass
class PlaceDetails:
    """One place on a map, close up: its QSOs by mode, and by operator."""

    key: str
    count: int
    mode_spec: PanelSpec
    by_mode: Result
    operator_spec: PanelSpec
    by_operator: Result


def place_details(
    data: Dataset,
    spec: PanelSpec,
    dim: str,
    key: str,
    *,
    now: float,
    window: str = "all",
    filters: dict[str, list] | None = None,
) -> PlaceDetails:
    """What was worked at ``key`` (a value of the map dimension ``dim``), within the
    map panel's own range and filters."""
    here = {k: list(v) for k, v in (filters or {}).items() if v}
    here[dim] = [key if key in here.get(dim, [key]) else _NOWHERE]
    base = PanelSpec(window=spec.window, limit=0).copy(filters=spec.filters)
    # The exact mode, so FT8 and FT4 can be told apart.
    modes = base.copy(group="mode")
    operators = base.copy(group="operator", split="mode_group")
    asked = {"now": now, "window": window, "filters": here}
    by_mode = compute(data, modes, **asked)
    count = int(by_mode.total or 0)
    return PlaceDetails(key, count, modes, by_mode, operators, compute(data, operators, **asked))


def color_steps(values: list[float], most: int = 5) -> list[float]:
    """Where each shade of a map starts, in ascending round numbers.

    Contest logs are lopsided (a thousand Americans, one Uruguayan), so when the values
    span more than a few times over, the steps grow by multiples rather than evenly.
    """
    found = sorted(v for v in values if v > 0)
    if not found:
        return []
    low, high = found[0], found[-1]
    if high / low <= 8:
        raw = [low + (high - low) * i / most for i in range(most)]
    else:
        raw = [low * (high / low) ** (i / most) for i in range(most)]
    whole = all(float(v).is_integer() for v in found)
    steps = [low]
    for value in raw[1:]:
        value = _round(value, whole)
        if steps[-1] < value <= high:
            steps.append(value)
    return steps


def _round(value: float, whole: bool) -> float:
    power = 10 ** math.floor(math.log10(value))
    lead = min((1, 1.5, 2, 3, 4, 5, 6, 8, 10), key=lambda m: abs(m - value / power))
    return float(max(1, round(lead * power))) if whole else lead * power


def step_of(value: float, steps: list[float]) -> int:
    """Which shade ``value`` gets, 0 being the lightest."""
    return max(0, sum(value >= s for s in steps) - 1)
