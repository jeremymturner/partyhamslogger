"""A log as columns: one value per QSO for everything it can be grouped by.

:class:`Dataset` is kept up to date with the live log. A new QSO at the end only
adds one entry to each column; anything else (an edit, a delete, a peer's older
QSO arriving late) rebuilds them, because dupes and new multipliers depend on
order.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache

from partyhams.contest.base import ContestConfig, ContestDefinition
from partyhams.core import cty
from partyhams.core.models import BANDS, QSO, Mode, ModeGroup
from partyhams.stats.geo import DIVIDED, name_of, place_of

DAY_S = 86_400
#: A log this long without a QSO is finished: longer than a night's sleep mid-contest.
FINISHED_AFTER_S = 12 * 3600
EXCHANGE_PREFIX = "ex:"
MODE_GROUP_LABELS = {"CW": "CW", "PHONE": "Phone", "DIGITAL": "Digital"}

#: Exchange fields that say where a station is, for the "Section / area" grouping.
_AREA_FIELDS = (
    "section", "state", "spc", "prov", "qth", "zone", "zone_pref", "county", "region",
    "dok", "canton", "rda", "oblast", "iota", "district", "dept", "grid",
)  # fmt: skip
_AREA_NUMERIC = frozenset({"zone", "zone_pref", "region"})  # a number is the area itself


@dataclass(frozen=True)
class Dimension:
    """Something QSOs can be grouped, split or filtered by."""

    id: str
    label: str
    #: True for what the *operator* was doing (who, when, band, mode); False for what
    #: was worked (section, country). An hourly rate divides by the time spent on the
    #: former; the latter share the whole time on the air.
    activity: bool = False
    #: Has an order of its own (time), so it isn't sorted by value.
    ordered: bool = False


TIME, HOUR, DAY = "time", "hour", "day"

DIMENSIONS: tuple[Dimension, ...] = (
    Dimension(TIME, "Time", activity=True, ordered=True),
    Dimension(HOUR, "Hour of day (UTC)", activity=True, ordered=True),
    Dimension(DAY, "Day (UTC)", activity=True, ordered=True),
    Dimension("operator", "Operator", activity=True),
    Dimension("station", "Station (computer)", activity=True),
    Dimension("station_call", "Station callsign", activity=True),
    Dimension("band", "Band", activity=True),
    Dimension("mode_group", "Mode", activity=True),
    Dimension("mode", "Mode (exact)", activity=True),
    Dimension("area", "Section / area"),
    Dimension("region", "State / province"),
    Dimension("country", "Country"),
    Dimension("continent", "Continent"),
    Dimension("cq_zone", "CQ zone"),
    Dimension("itu_zone", "ITU zone"),
    Dimension("prefix", "Callsign prefix"),
    Dimension("call", "Callsign"),
)
#: What the map panels go by. Not offered for grouping, but a click on a map filters
#: by them.
_MAP_DIMENSIONS = (
    Dimension("land", "Place"),  # an outline on the world map
    Dimension("unit", "Place"),  # the same, but states and provinces where known
    Dimension("spot", "Section / grid"),
    Dimension("map_country", "Country"),  # Alaska and Hawaii are in the USA
    Dimension("map_continent", "Continent"),  # where they are, not where the call's from
)
_PLACES = frozenset({"region", "land", "unit", "spot", "map_country"})
_BY_ID = {d.id: d for d in DIMENSIONS + _MAP_DIMENSIONS}

_BAND_ORDER = {b.label: i for i, b in enumerate(BANDS)}
_MODE_ORDER = {m.value: i for i, m in enumerate(Mode)}
_GROUP_ORDER = {g.value: i for i, g in enumerate(ModeGroup)}


@lru_cache(maxsize=50_000)
def _country(call: str) -> cty.CountryInfo | None:
    return cty.lookup(call)


def _of_country(get: Callable[[cty.CountryInfo], object]) -> Callable[[QSO], str]:
    def value(qso: QSO) -> str:
        info = _country(qso.call)
        return str(get(info)) if info is not None else ""

    return value


def _unit(qso: QSO) -> str:
    place = place_of(qso)
    return place.region if place.region and place.country in DIVIDED else place.land


_VALUES: dict[str, Callable[[QSO], str]] = {
    "region": lambda q: place_of(q).region,
    "land": lambda q: place_of(q).land,
    "unit": _unit,
    "spot": lambda q: place_of(q).spot,
    "map_country": lambda q: place_of(q).country,
    "map_continent": lambda q: place_of(q).continent,
    "operator": lambda q: q.operator.upper(),
    "station": lambda q: q.station_id,
    "station_call": lambda q: q.station_callsign.upper(),
    "band": lambda q: q.band_label,
    "mode_group": lambda q: q.mode_group.value,
    "mode": lambda q: q.mode.value,
    "country": _of_country(lambda i: i.entity),
    "continent": _of_country(lambda i: i.continent),
    "cq_zone": _of_country(lambda i: i.cq_zone),
    "itu_zone": _of_country(lambda i: i.itu_zone),
    "prefix": lambda q: cty.wpx_prefix(q.call),
    "call": lambda q: q.call.upper(),
}


class Dataset:
    """The live log, column by column. Call :meth:`update` when the log changes."""

    def __init__(self) -> None:
        self._reset()
        self._signature: object = None
        self.contest: ContestDefinition | None = None

    def _reset(self) -> None:
        self.qsos: list[QSO] = []
        self.times: list[float] = []  # epoch seconds, ascending
        self.dupes: list[bool] = []
        self.points: list[int] = []  # 0 for a dupe
        self.new_mults: list[int] = []  # multipliers this QSO was the first to work
        self._seen: set[tuple] = set()
        self._mults: set[tuple[str, str]] = set()
        self._columns: dict[str, list] = {}
        self._area_field: str | None = None
        #: Scratch space for compute(), dropped whenever the log changes.
        self.cache: dict = {}

    def update(self, qsos: list[QSO], contest: ContestDefinition, config: ContestConfig) -> bool:
        """Bring the columns up to date with ``qsos`` (in time order). True if changed."""
        # Points and multipliers can depend on our own station (country, power).
        signature = (id(contest), config.my_call, repr(config.sent_exchange), repr(config.extra))
        old = len(self.qsos)
        same_start = (
            signature == self._signature
            and len(qsos) >= old
            and all(a is b for a, b in zip(self.qsos, qsos, strict=False))
        )
        if same_start and len(qsos) == old:
            return False
        if not same_start:
            self._reset()
            self.contest, self._signature = contest, signature
            names = [f.name for f in contest.exchange_fields()]
            self._area_field = next((n for n in _AREA_FIELDS if n in names), None)
            old = 0
        self.cache = {}
        for qso in qsos[old:]:
            self._append(qso, contest)
        return True

    def finished(self, clock: float) -> bool:
        """True once the last QSO is so old that the event must be over."""
        return bool(self.times) and clock - self.times[-1] > FINISHED_AFTER_S

    def as_of(self, clock: float) -> float:
        """The moment "the last hour" counts back from: now, or a finished log's last
        QSO, so that it shows the closing hour rather than nothing."""
        return self.times[-1] if self.finished(clock) else clock

    def _append(self, qso: QSO, contest: ContestDefinition) -> None:
        # Mirrors ContestDefinition.score: the first QSO in a dupe slot earns the credit.
        key = contest.dupe_key(qso)
        dupe = key in self._seen
        self._seen.add(key)
        fresh = set() if dupe else contest.multipliers(qso) - self._mults
        self._mults |= fresh
        self.qsos.append(qso)
        self.times.append(qso.timestamp.timestamp())
        self.dupes.append(dupe)
        self.points.append(0 if dupe else contest.qso_points(qso))
        self.new_mults.append(len(fresh))
        for dim_id, column in self._columns.items():
            column.append(self._value(dim_id, len(self.qsos) - 1))

    # ------------------------------------------------------------------ #
    # dimensions
    # ------------------------------------------------------------------ #
    def dimensions(self) -> list[Dimension]:
        """Everything this log can be grouped by, its contest's exchange included."""
        out = [self.dimension(d.id) for d in DIMENSIONS]
        if self.contest is not None:
            out += [
                self.dimension(EXCHANGE_PREFIX + f.name) for f in self.contest.exchange_fields()
            ]
        return out

    def dimension(self, dim_id: str) -> Dimension:
        if dim_id.startswith(EXCHANGE_PREFIX):
            return Dimension(dim_id, f"Exchange: {self._exchange_label(dim_id[3:])}")
        if dim_id == "area" and self.contest is not None:
            field = self._area_field
            return Dimension("area", self._exchange_label(field) if field else "Country / area")
        return _BY_ID.get(dim_id) or Dimension(dim_id, dim_id)

    def _exchange_label(self, name: str) -> str:
        fields = self.contest.exchange_fields() if self.contest is not None else []
        return next((f.label for f in fields if f.name == name), name.capitalize())

    def has_dimension(self, dim_id: str) -> bool:
        """False for an unknown id, or another contest's exchange field."""
        if not dim_id.startswith(EXCHANGE_PREFIX):
            return dim_id in _BY_ID
        name = dim_id[3:]
        fields = self.contest.exchange_fields() if self.contest is not None else []
        return any(f.name == name for f in fields) or any(
            q.exchange_rcvd.get(name) for q in self.qsos
        )

    def column(self, dim_id: str) -> list:
        """The value of ``dim_id`` for every QSO ("" = none). TIME has no column of
        its own: it is :attr:`times`, put into buckets by the panel."""
        if dim_id not in self._columns:
            self._columns[dim_id] = [self._value(dim_id, i) for i in range(len(self.qsos))]
        return self._columns[dim_id]

    def _value(self, dim_id: str, i: int):
        qso = self.qsos[i]
        if dim_id == HOUR:
            return int(self.times[i] % DAY_S // 3600)
        if dim_id == DAY:
            return int(self.times[i] // DAY_S * DAY_S)
        if dim_id.startswith(EXCHANGE_PREFIX):
            return qso.exchange_rcvd.get(dim_id[3:], "").strip().upper()
        if dim_id == "area":
            return self._area(qso)
        return _VALUES[dim_id](qso)

    def _area(self, qso: QSO) -> str:
        field = self._area_field
        value = qso.exchange_rcvd.get(field, "").strip().upper() if field else ""
        if field and value and (field in _AREA_NUMERIC or not value.isdigit()):
            return value
        # DX stations send a serial (or nothing) where others send a state.
        info = _country(qso.call) if (value or not field) else None
        return info.entity if info is not None else ""

    def values(self, dim_id: str) -> list[tuple[object, str, int]]:
        """``(key, label, QSOs)`` for every value in the log, in natural order."""
        counts = Counter(self.column(dim_id))
        keys = sorted(counts, key=lambda k: natural_key(dim_id, k))
        return [(k, self.label(dim_id, k), counts[k]) for k in keys]

    def label(self, dim_id: str, key) -> str:
        if key == "" or key is None:
            return "(none)"
        if dim_id == DAY:
            return day_label(key)
        if dim_id == HOUR:
            return f"{key:02d}Z"
        if dim_id == "mode_group":
            return MODE_GROUP_LABELS.get(key, key)
        if dim_id == "station":
            return self._station_label(key)
        if dim_id in _PLACES:
            return name_of(key)
        return str(key)

    def _station_label(self, station_id: str) -> str:
        labels = self.cache.setdefault("stations", {})
        if not labels:
            labels.update({q.station_id: q.operator for q in self.qsos})  # last one wins
        operator = labels.get(station_id, "")
        return f"{operator} · {station_id[:4]}" if operator else station_id[:8]


def day_label(epoch: float) -> str:
    """``Sat 27 Jun``, in UTC."""
    when = datetime.fromtimestamp(epoch, UTC)
    return f"{when:%a} {when.day} {when:%b}"


def natural_key(dim_id: str, key) -> tuple:
    """Sort key for a dimension's own order: bands by frequency, numbers by value."""
    if key == "" or key is None:
        return (2, 0, "")
    order = {"band": _BAND_ORDER, "mode": _MODE_ORDER, "mode_group": _GROUP_ORDER}.get(dim_id)
    if order is not None:
        return (0, order.get(key, 99), str(key))
    if isinstance(key, int) or str(key).isdigit():
        return (0, int(key), "")
    return (1, 0, str(key))
