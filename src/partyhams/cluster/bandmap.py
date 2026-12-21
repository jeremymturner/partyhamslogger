"""The bandmap: which stations are where, from cluster spots (Qt-free).

:class:`Bandmap` holds one entry per station, band and mode group, with each spotter's
latest report of it, and drops it once it goes quiet. It answers the operator's
questions: who is on this frequency (the entry window's call hint), and who is next
up or down the band.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

from partyhams.cluster import Spot
from partyhams.cluster.pota_spots import Park, PotaSpot
from partyhams.cluster.spot_filter import SpotFilter
from partyhams.core.models import Mode, ModeGroup, band_for_freq, mode_group_for

#: Two dial readings this close are the same frequency (radios round to 10 Hz).
SAME_FREQ_HZ = 20

_COMMENT_MODES: list[tuple[re.Pattern[str], Mode | None]] = [
    (re.compile(r"\bFT8\b", re.I), Mode.FT8),
    (re.compile(r"\bFT4\b", re.I), Mode.FT4),
    (re.compile(r"\bRTTY\b", re.I), Mode.RTTY),
    (re.compile(r"\bPSK(31|63|125)?\b", re.I), Mode.PSK31),
    (re.compile(r"\bCW\b|\bWPM\b", re.I), Mode.CW),
    (re.compile(r"\bLSB\b", re.I), Mode.LSB),
    (re.compile(r"\bUSB\b", re.I), Mode.USB),
    (re.compile(r"\bSSB\b", re.I), None),  # sideband by frequency
]
_FM_RE = re.compile(r"\bFM\b", re.I)
#: Where a comment's "FM" can mean the mode, in kHz. Elsewhere it's short for "from"
#: ("tnx fm Ohio").
_FM_KHZ = ((29_500, 29_700), (51_000, 54_000), (144_500, 148_000), (222_000, 450_000))
# Per band, in kHz: (top of CW, top of the data segment); phone is above that.
_SEGMENTS: dict[str, tuple[float, float]] = {
    "160m": (1840, 1843), "80m": (3570, 3600), "60m": (0, 0), "40m": (7070, 7125),
    "30m": (10130, 10150), "20m": (14070, 14112), "17m": (18095, 18110),
    "15m": (21070, 21150), "12m": (24915, 24930), "10m": (28070, 28190),
    "6m": (50100, 50100), "2m": (144100, 144100),
}  # fmt: skip
#: FT8 dial frequencies (kHz): signals sit within 3 kHz above.
_FT8_KHZ = (1840, 3573, 7074, 10136, 14074, 18100, 21074, 24915, 28074, 50313, 50323, 144174)


def sideband_for(freq_hz: int) -> Mode:
    """The conventional sideband: LSB below 10 MHz except on 60 m."""
    return Mode.LSB if freq_hz < 10_000_000 and not 5_000_000 < freq_hz < 6_000_000 else Mode.USB


ALL_MODES = frozenset(ModeGroup)


def infer_mode(
    freq_hz: int,
    band: str,
    comment: str,
    contest_modes: frozenset[ModeGroup] = ALL_MODES,
    radio: ModeGroup | None = None,
) -> Mode:
    """A spot's mode: what its comment says, else the band plan.

    Contests spill into the data segments, so in one with no digital modes a spot
    there is CW or phone: whichever the contest uses, or the radio is on.
    """
    for pattern, mode in _COMMENT_MODES:
        if pattern.search(comment):
            return mode or sideband_for(freq_hz)
    khz = freq_hz / 1000
    if _FM_RE.search(comment) and any(low <= khz <= high for low, high in _FM_KHZ):
        return Mode.FM
    cw_top, data_top = _SEGMENTS.get(band, (0, 0))
    if khz < cw_top or (band == "160m" and contest_modes == {ModeGroup.CW}):
        return Mode.CW  # CW contests fill 160 m well past its usual CW end
    if ModeGroup.DIGITAL not in contest_modes:
        if khz < data_top:
            phone = ModeGroup.PHONE in contest_modes and (
                ModeGroup.CW not in contest_modes or radio is ModeGroup.PHONE
            )
            return sideband_for(freq_hz) if phone else Mode.CW
        return sideband_for(freq_hz)
    if any(0 <= khz - f <= 3 for f in _FT8_KHZ):
        return Mode.FT8
    if khz < data_top:
        return Mode.RTTY
    return sideband_for(freq_hz)


@dataclass(frozen=True)
class Report:
    """One spotter's latest spot of a station."""

    spotter: str
    freq_hz: int
    mode: Mode
    comment: str
    is_skimmer: bool
    heard: float  # time.monotonic()
    #: For a spot from POTA's own list: the park, and when POTA drops the spot.
    park: Park | None = None
    expires: float | None = None
    spot_id: int | None = None

    def is_stale(self, now: float, max_age_s: float) -> bool:
        return now - self.heard > max_age_s if self.expires is None else now > self.expires


@dataclass(frozen=True)
class BandmapEntry:
    """One station on the bandmap: who reported it, latest report last."""

    call: str
    band: str
    group: ModeGroup
    first: float  # when it was first heard, since it last dropped off the map
    reports: tuple[Report, ...]

    @property
    def latest(self) -> Report:
        return self.reports[-1]

    @property
    def freq_hz(self) -> int:
        return self.latest.freq_hz

    @property
    def mode(self) -> Mode:
        return self.latest.mode

    @property
    def spotter(self) -> str:
        return self.latest.spotter

    @property
    def comment(self) -> str:
        return self.latest.comment

    @property
    def heard(self) -> float:
        return self.latest.heard

    @property
    def park(self) -> Park | None:
        """The park they're activating, if POTA lists them."""
        return next((r.park for r in reversed(self.reports) if r.park is not None), None)

    @property
    def key(self) -> tuple[str, str, ModeGroup]:
        return (self.call, self.band, self.group)


class Bandmap:
    """Every spot received, seen through a :class:`SpotFilter`.

    The lookups (:meth:`entries`, :meth:`current`, :meth:`at`) return only what the
    filter lets through; nothing is discarded, so loosening it brings spots back.
    """

    def __init__(self) -> None:
        self._entries: dict[tuple[str, str, ModeGroup], BandmapEntry] = {}
        self._filter = SpotFilter()
        self._visible: dict[tuple[str, str, ModeGroup], BandmapEntry] | None = None
        self._removed: set[int] = set()  # POTA spots the operator removed
        #: For spots that don't name a mode: the contest's modes, and the radio's now.
        self.contest_modes: frozenset[ModeGroup] = ALL_MODES
        self.radio_group: ModeGroup | None = None

    def _mode(self, freq_hz: int, band: str, comment: str) -> Mode:
        return infer_mode(freq_hz, band, comment, self.contest_modes, self.radio_group)

    def __len__(self) -> int:
        return len(self._entries)

    @property
    def filter(self) -> SpotFilter:
        return self._filter

    @filter.setter
    def filter(self, value: SpotFilter) -> None:
        self._filter = value
        self._visible = None

    def _shown(self) -> dict[tuple[str, str, ModeGroup], BandmapEntry]:
        if self._visible is None:
            passed = ((k, self._filter.apply(e)) for k, e in self._entries.items())
            self._visible = {k: e for k, e in passed if e is not None}
        return self._visible

    def add(self, spot: Spot, now: float) -> BandmapEntry | None:
        """Add or refresh a spot (the newest report wins); returns the station
        unfiltered. None if out of band."""
        if spot.band == "?":
            return None
        mode = self._mode(spot.freq_hz, spot.band, spot.comment)
        report = Report(spot.spotter, spot.freq_hz, mode, spot.comment, spot.is_skimmer, now)
        key = (spot.dx_call, spot.band, mode_group_for(mode))
        old = self._entries.get(key)
        # A POTA report stays, even from the same person: it's what knows the park.
        kept = (r for r in old.reports if r.spotter != spot.spotter or r.park) if old else ()
        others = tuple(kept)
        entry = BandmapEntry(*key, first=old.first if old else now, reports=(*others, report))
        self._entries[key] = entry
        if self._visible is not None:  # refilter just this station: feeds are busy
            shown = self._filter.apply(entry)
            if shown is not None:
                self._visible[key] = shown
            else:
                self._visible.pop(key, None)
        return entry

    def set_pota(self, spots: Iterable[PotaSpot], now: float) -> dict[int, BandmapEntry]:
        """Replace everything from POTA's list with this snapshot of it. Returns, for
        each spot id, an entry holding just that spot."""
        first = {key: e.first for key, e in self._entries.items()}
        for key, entry in list(self._entries.items()):
            others = tuple(r for r in entry.reports if r.park is None)
            if not others:
                del self._entries[key]
            elif len(others) < len(entry.reports):
                self._entries[key] = replace(entry, reports=others)
        out = {}
        spots = list(spots)
        self._removed &= {spot.spot_id for spot in spots}
        for spot in spots:
            if spot.spot_id in self._removed:
                continue  # until someone spots them again
            band = band_for_freq(spot.freq_hz)
            if band is None:
                continue
            mode = spot.mode or self._mode(
                spot.freq_hz, band.label, spot.mode_text or spot.comment
            )
            report = Report(
                spot.spotter,
                spot.freq_hz,
                mode,
                spot.comment,
                spot.is_skimmer,
                heard=now - spot.age_s,
                park=spot.park,
                expires=now + spot.expires_s,
                spot_id=spot.spot_id,
            )
            key = (spot.call, band.label, mode_group_for(mode))
            old = self._entries.get(key)
            reports = sorted((*(old.reports if old else ()), report), key=lambda r: r.heard)
            since = first.get(key, report.heard)
            self._entries[key] = BandmapEntry(*key, first=since, reports=tuple(reports))
            out[spot.spot_id] = BandmapEntry(*key, first=since, reports=(report,))
        self._visible = None
        return out

    def current(self, entry: BandmapEntry) -> BandmapEntry | None:
        """The latest version of ``entry``, or None if it has left the map."""
        return self._shown().get(entry.key)

    def remove(self, entry: BandmapEntry) -> None:
        """Take a station off the map until it's next spotted."""
        gone = self._entries.pop(entry.key, None)
        if gone is not None:
            self._removed |= {r.spot_id for r in gone.reports if r.spot_id is not None}
        self._visible = None

    def clear(self) -> None:
        self._entries.clear()
        self._visible = None

    def expire(self, now: float, max_age_s: float) -> bool:
        """Drop reports older than ``max_age_s``, and stations with none left. True if
        any went."""
        changed = False
        for key, entry in list(self._entries.items()):
            fresh = tuple(r for r in entry.reports if not r.is_stale(now, max_age_s))
            if len(fresh) == len(entry.reports):
                continue
            changed = True
            if fresh:
                self._entries[key] = replace(entry, reports=fresh)
            else:
                del self._entries[key]
        if changed:
            self._visible = None
        return changed

    def entries(
        self, band: str | None = None, group: ModeGroup | None = None
    ) -> list[BandmapEntry]:
        """Entries lowest frequency first, optionally on one band / mode group."""
        return sorted(
            (e for e in self._shown().values() if _matches(e, band, group)), key=_order
        )

    def total(self, band: str | None = None, group: ModeGroup | None = None) -> int:
        """How many stations there are before filtering (not counting ourselves)."""
        return sum(
            _matches(e, band, group) and not self._filter.is_me(e.call)
            for e in self._entries.values()
        )

    def at(self, freq_hz: int, group: ModeGroup, tolerance_hz: int) -> BandmapEntry | None:
        """The station the dial is on: the closest within tolerance, else None.

        FT8/FT4 stations share one dial frequency, so they never identify a call.
        """
        near = [
            e
            for e in self._shown().values()
            if e.group == group
            and e.mode not in (Mode.FT8, Mode.FT4)
            and abs(e.freq_hz - freq_hz) <= tolerance_hz
        ]
        return min(near, key=lambda e: (abs(e.freq_hz - freq_hz), -e.heard), default=None)


def _matches(entry: BandmapEntry, band: str | None, group: ModeGroup | None) -> bool:
    return (band is None or entry.band == band) and (group is None or entry.group == group)


def _order(entry: BandmapEntry) -> tuple[int, str]:
    return (entry.freq_hz, entry.call)


def next_entry(
    entries: Iterable[BandmapEntry],
    freq_hz: int,
    direction: int,
    current: BandmapEntry | None = None,
    wanted: Callable[[BandmapEntry], bool] = lambda _e: True,
    tolerance_hz: int = SAME_FREQ_HZ,
) -> BandmapEntry | None:
    """The next wanted station up (+1) or down (-1) the band from ``freq_hz``.

    ``current`` is the station we last jumped to: while the dial is still on it
    (within ``tolerance_hz``, since the operator may have zero-beat it), stepping
    continues from that call, so stations sharing a frequency are each visited in
    turn. Doesn't wrap at the band edge.
    """
    on_current = current is not None and abs(current.freq_hz - freq_hz) <= tolerance_hz
    if on_current:
        here = _order(current)
        # Skip the station itself: a fresh spot may have nudged its frequency.
        ahead = [
            e
            for e in entries
            if e.key != current.key and (_order(e) > here if direction > 0 else _order(e) < here)
        ]
    else:
        ahead = [e for e in entries if (e.freq_hz - freq_hz) * direction > SAME_FREQ_HZ]
    ahead = [e for e in ahead if wanted(e)]
    if not ahead:
        return None
    return min(ahead, key=_order) if direction > 0 else max(ahead, key=_order)


def layout_labels(ys: list[float], height: float, row: float) -> list[float]:
    """Spread label positions so none overlap, staying near their true ``ys``.

    ``ys`` must be ascending and fit (``len(ys) * row <= height``); the results are
    label centres within ``0..height``.
    """
    out: list[float] = []
    floor = row / 2
    for y in ys:
        y = max(y, floor)
        out.append(y)
        floor = y + row
    ceiling = height - row / 2
    for i in range(len(out) - 1, -1, -1):
        out[i] = min(out[i], ceiling)
        ceiling = out[i] - row
    return out
