"""Which spots the operator wants to see (Qt-free).

Filtering happens here rather than with commands to the node, so it works the same on
every cluster, takes effect at once, and can be undone without losing any spots.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import TYPE_CHECKING

from partyhams.core import cty

if TYPE_CHECKING:
    from partyhams.cluster.bandmap import BandmapEntry, Report

CONTINENTS = {
    "NA": "North America",
    "SA": "South America",
    "EU": "Europe",
    "AF": "Africa",
    "AS": "Asia",
    "OC": "Oceania",
}
SOURCES = {
    "all": "People and skimmers",
    "people": "People only",
    "skimmers": "Skimmers only",
}

_SSID_RE = re.compile(r"(-\d+)?(-?#)?$")
_BEACON_RE = re.compile(r"\b(BEACON|NCDXF|BCN)\b", re.IGNORECASE)


def base_call(spotter: str) -> str:
    """``KM3T-2-#`` -> ``KM3T``."""
    return _SSID_RE.sub("", spotter.upper())


@lru_cache(maxsize=20_000)
def locate(call: str) -> tuple[str, str]:
    """(continent, country) of a call; blanks if unknown."""
    info = cty.lookup(call)
    return (info.continent, info.entity) if info else ("", "")


def country_of(call: str) -> str:
    return locate(call)[1]


@dataclass(frozen=True)
class SpotFilter:
    """An empty set of continents means anywhere. Stations and spotters whose location
    can't be worked out always pass."""

    source: str = "all"
    spotter_continents: frozenset[str] = frozenset()
    #: A station heard only by skimmers needs this many different ones: a lone skimmer
    #: is often a miscopied call.
    min_skimmers: int = 1
    dx_continents: frozenset[str] = frozenset()
    #: Hide stations in this country ("" = hide none).
    hide_country: str = ""
    hide_beacons: bool = False
    #: Only stations on POTA's own list.
    pota_only: bool = False
    #: For those stations, where: "OH", "US-OH" or "US". Empty = anywhere.
    pota_locations: frozenset[str] = frozenset()
    blocked_calls: frozenset[str] = frozenset()
    blocked_spotters: frozenset[str] = frozenset()
    #: Our own call: always left out, since we can't work ourselves.
    my_call: str = ""

    def is_me(self, call: str) -> bool:
        return bool(self.my_call) and (
            call == self.my_call or self.my_call in call.split("/")
        )

    def _report_ok(self, report: Report) -> bool:
        if self.source != "all" and report.is_skimmer != (self.source == "skimmers"):
            return False
        if self.hide_beacons and _BEACON_RE.search(report.comment):
            return False
        call = base_call(report.spotter)
        if call in self.blocked_spotters:
            return False
        return _in(self.spotter_continents, locate(call)[0])

    def apply(self, entry: BandmapEntry) -> BandmapEntry | None:
        """``entry`` as the wanted spotters report it, or None to hide it."""
        if self.is_me(entry.call) or entry.call in self.blocked_calls:
            return None
        continent, country = locate(entry.call)
        if not _in(self.dx_continents, continent):
            return None
        if self.hide_country and country == self.hide_country:
            return None
        park = entry.park
        if self.pota_only and park is None:
            return None
        if park is not None and self.pota_locations:
            codes = {part for loc in park.locations for part in (loc, *loc.split("-", 1))}
            if not codes & self.pota_locations:
                return None
        reports = tuple(r for r in entry.reports if self._report_ok(r))
        if not reports:
            return None
        # POTA pairs skimmer spots with activations it knows of, so one is enough.
        if park is None and all(r.is_skimmer for r in reports):
            if len({base_call(r.spotter) for r in reports}) < self.min_skimmers:
                return None
        return entry if len(reports) == len(entry.reports) else replace(entry, reports=reports)


def _in(wanted: frozenset[str], continent: str) -> bool:
    return not wanted or not continent or continent in wanted
