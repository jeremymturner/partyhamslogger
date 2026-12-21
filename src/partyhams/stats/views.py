"""What the user builds: panels, and the dashboards that hold them (Qt-free).

Persisted as the ``stats`` object in ``state.json``. ``from_dict`` tolerates a
hand-edited or older file: anything unusable falls back to its default.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace

#: Chart kinds: id -> label.
CHARTS = {
    "bars": "Bars",
    "line": "Lines",
    "heatmap": "Heat map",
    "table": "Table",
    "number": "Big numbers",
    "map": "Map",
}

#: What a map panel shows: id -> label.
MAP_VIEWS = {"world": "World", "continent": "Continent", "country": "Country"}


@dataclass(frozen=True)
class Measure:
    id: str
    label: str
    short: str  # table heading
    #: Parts add up to the whole, so it can be stacked, or shown as a percentage.
    additive: bool = True
    decimals: int = 0


MEASURES: dict[str, Measure] = {
    m.id: m
    for m in (
        Measure("qsos", "QSOs", "QSOs"),
        Measure("rate", "QSOs per hour", "QSOs/h", additive=False, decimals=1),
        Measure("points", "QSO points", "Points"),
        Measure("points_rate", "Points per hour", "Pts/h", additive=False, decimals=1),
        Measure("points_avg", "Points per QSO", "Pts/QSO", additive=False, decimals=2),
        Measure("mults", "New multipliers", "New mults"),
        Measure("calls", "Different callsigns", "Calls", additive=False),
        Measure("dupes", "Dupes", "Dupes"),
        Measure("hours", "Hours on the air", "Hours", additive=False, decimals=1),
    )
}

#: ``PanelSpec.split`` for a table with one column per measure.
SPLIT_MEASURES = "@measures"

#: How values are shown: id -> label.
SHOW_AS = {
    "value": "Values",
    "percent": "% of the total",
    "share": "% within each row",
    "running": "Running total",
}

SORTS = {
    "auto": "Automatic",
    "value": "Highest first",
    "value_asc": "Lowest first",
    "name": "By name",
    "name_desc": "By name, reversed",
}

#: Time ranges: id -> (label, seconds). "" in a panel follows the dashboard's.
WINDOWS: dict[str, tuple[str, int | None]] = {
    "all": ("Whole log", None),
    "15m": ("Last 15 minutes", 900),
    "30m": ("Last 30 minutes", 1800),
    "1h": ("Last hour", 3600),
    "2h": ("Last 2 hours", 7200),
    "4h": ("Last 4 hours", 14_400),
    "8h": ("Last 8 hours", 28_800),
    "12h": ("Last 12 hours", 43_200),
    "24h": ("Last 24 hours", 86_400),
    "48h": ("Last 48 hours", 172_800),
    "today": ("Today (UTC)", None),
}

#: Time steps in minutes: 0 picks one to suit the range.
BUCKETS = {
    0: "Automatic",
    5: "5 minutes",
    10: "10 minutes",
    15: "15 minutes",
    30: "30 minutes",
    60: "1 hour",
    120: "2 hours",
    240: "4 hours",
    1440: "1 day",
}

GRID_COLUMNS = 4
MAX_HEIGHT = 4
MAX_LIMIT = 500


@dataclass
class PanelSpec:
    """One panel: a measure, grouped one way, optionally split another."""

    title: str = ""  # "" = describe itself
    chart: str = "bars"
    measure: str = "qsos"
    group: str = "operator"  # "" = everything together
    split: str = ""  # a second dimension, or SPLIT_MEASURES
    #: Measures shown when ``split`` is SPLIT_MEASURES.
    columns: list[str] = field(default_factory=lambda: ["qsos", "rate", "points", "mults"])
    stacked: bool = True
    show_as: str = "value"
    window: str = ""
    bucket: int = 0
    #: Only count QSOs whose value for the dimension is one of these.
    filters: dict[str, list] = field(default_factory=dict)
    sort: str = "auto"
    sort_column: str = ""  # which split value to sort by; "" = the total
    limit: int = 20  # 0 = all
    width: int = 2  # of GRID_COLUMNS
    height: int = 2
    #: For a map: how much of the world, and which continent or country ("" = the one
    #: with the most QSOs).
    map_view: str = "world"
    map_area: str = ""

    def copy(self, **changes) -> PanelSpec:
        base = replace(self, columns=list(self.columns), filters=_copy_filters(self.filters))
        return replace(base, **changes)

    @classmethod
    def from_dict(cls, data: object) -> PanelSpec:
        out = cls()
        if not isinstance(data, dict):
            return out
        for name in ("title", "group", "split", "sort_column", "map_area"):
            if isinstance(data.get(name), str):
                setattr(out, name, data[name])
        for name, allowed in (
            ("chart", CHARTS), ("measure", MEASURES), ("show_as", SHOW_AS), ("sort", SORTS),
            ("window", {"": "", **WINDOWS}), ("bucket", BUCKETS), ("map_view", MAP_VIEWS),
        ):  # fmt: skip
            value = data.get(name)
            if isinstance(value, str | int) and value in allowed:
                setattr(out, name, value)
        out.stacked = bool(data.get("stacked", True))
        columns = data.get("columns")
        if isinstance(columns, list):
            chosen = [c for c in columns if isinstance(c, str) and c in MEASURES]
            out.columns = chosen or out.columns
        filters = data.get("filters")
        if isinstance(filters, dict):
            out.filters = {
                k: [x for x in v if isinstance(x, str | int)]
                for k, v in filters.items()
                if isinstance(v, list)
            }
        out.limit = _clamp(data.get("limit"), 0, MAX_LIMIT, out.limit)
        out.width = _clamp(data.get("width"), 1, GRID_COLUMNS, out.width)
        out.height = _clamp(data.get("height"), 1, MAX_HEIGHT, out.height)
        return out


@dataclass
class Dashboard:
    name: str = "Dashboard"
    window: str = "all"
    panels: list[PanelSpec] = field(default_factory=list)

    def copy(self, **changes) -> Dashboard:
        return replace(replace(self, panels=[p.copy() for p in self.panels]), **changes)

    @classmethod
    def from_dict(cls, data: object) -> Dashboard:
        if not isinstance(data, dict):
            return cls()
        panels = data.get("panels")
        window = data.get("window")
        return cls(
            name=str(data.get("name") or "Dashboard"),
            window=window if isinstance(window, str) and window in WINDOWS else "all",
            panels=[PanelSpec.from_dict(p) for p in panels] if isinstance(panels, list) else [],
        )


@dataclass
class StatsSettings:
    dashboards: list[Dashboard] = field(default_factory=lambda: starter_dashboards())
    current: int = 0
    #: Whether the window was open, so it comes back on the next launch.
    window_open: bool = False
    geometry: str = ""  # Qt's saved geometry, base64

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: object) -> StatsSettings:
        if not isinstance(data, dict):
            return cls()
        saved = data.get("dashboards")
        boards = [Dashboard.from_dict(d) for d in saved] if isinstance(saved, list) else []
        out = cls(dashboards=boards) if boards else cls()
        out.current = _clamp(data.get("current"), 0, len(out.dashboards) - 1, 0)
        out.window_open = bool(data.get("window_open", False))
        geometry = data.get("geometry")
        out.geometry = geometry if isinstance(geometry, str) else ""
        return out


def _copy_filters(filters: dict[str, list]) -> dict[str, list]:
    return {k: list(v) for k, v in filters.items()}


def _clamp(value: object, low: int, high: int, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(low, min(high, value))


def starter_dashboards() -> list[Dashboard]:
    """The dashboards a new user starts with. They're ordinary ones: edit or delete."""
    p = PanelSpec
    return [
        Dashboard("Overview", panels=[
            p(title="QSOs", chart="number", group="", width=1, height=1),
            p(title="QSOs in the last hour", chart="number", group="", window="1h",
              width=1, height=1),
            p(title="Average rate while on the air", chart="number", measure="rate", group="",
              width=1, height=1),
            p(title="Different callsigns", chart="number", measure="calls", group="",
              width=1, height=1),
            p(measure="rate", group="time", split="mode_group", width=4, height=2),
            p(group="operator", split="mode_group", width=2, height=2),
            p(group="band", split="mode_group", sort="name", width=2, height=2),
        ]),
        Dashboard("Operators", panels=[
            p(title="Scoreboard", chart="table", group="operator", split=SPLIT_MEASURES,
              columns=["qsos", "rate", "hours", "points", "mults", "calls", "dupes"],
              sort="value", limit=0, width=4, height=2),
            p(measure="rate", group="operator", split="mode_group", stacked=False,
              width=2, height=2),
            p(title="Who's hot: QSOs in the last hour", group="operator", window="1h",
              width=2, height=2),
            p(chart="line", measure="rate", group="time", split="operator", width=2, height=2),
            p(chart="line", group="time", split="operator", show_as="running",
              width=2, height=2),
        ]),
        Dashboard("Rate", panels=[
            p(title="Last 15 minutes", chart="number", group="", window="15m",
              width=1, height=1),
            p(title="Last hour", chart="number", group="", window="1h", width=1, height=1),
            p(title="Last 4 hours, per hour on the air", chart="number", measure="rate",
              group="", window="4h", width=1, height=1),
            p(title="New multipliers in the last hour", chart="number", measure="mults",
              group="", window="1h", width=1, height=1),
            p(measure="rate", group="time", split="band", width=4, height=2),
            p(chart="line", measure="qsos", group="hour", split="day", width=2, height=2),
            p(chart="heatmap", group="operator", split="time", width=2, height=2),
        ]),
        Dashboard("Bands & modes", panels=[
            p(chart="heatmap", group="band", split="time", sort="name", limit=0,
              width=4, height=2),
            p(measure="rate", group="band", split="mode_group", stacked=False, sort="name",
              width=2, height=2),
            p(chart="heatmap", group="operator", split="band", width=2, height=2),
            p(group="band", split="mode_group", show_as="share", sort="name",
              width=2, height=2),
            p(measure="mults", group="band", sort="name", width=2, height=2),
        ]),
        Dashboard("Map", panels=[
            p(chart="map", width=4, height=4),
            p(group="region", limit=60, width=2, height=2),
            p(group="country", limit=60, width=2, height=2),
        ]),
        Dashboard("Sections & countries", panels=[
            p(group="area", split="mode_group", limit=30, width=2, height=4),
            p(measure="mults", group="time", split="operator", width=2, height=2),
            p(chart="heatmap", group="area", split="band", limit=30, width=2, height=4),
            p(group="country", width=1, height=2),
            p(group="continent", width=1, height=2),
            p(title="Per hour by section and operator", chart="table", measure="rate",
              group="area", split="operator", limit=0, width=2, height=2),
        ]),
    ]  # fmt: skip
