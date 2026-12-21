"""Where a QSO was, for the map panels (Qt-free).

The outlines come from ``core/data/map.json`` (built by ``scripts/build_map_data.py``
from Natural Earth). Each DXCC entity big enough to draw has its own shape; the US and
Canada are divided into states and provinces as well. A station's state is known only
if the exchange gives it: an ARRL section, or a state / province field.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

from partyhams.contest.sections import ARRL_SECTIONS
from partyhams.core import cty
from partyhams.core.models import QSO

MAP_FILE = Path(__file__).parent.parent / "core" / "data" / "map.json"

CONTINENTS = {
    "NA": "North America",
    "SA": "South America",
    "EU": "Europe",
    "AF": "Africa",
    "AS": "Asia",
    "OC": "Oceania",
    "AN": "Antarctica",
}
#: Countries drawn state by state.
DIVIDED = ("USA", "CAN")

#: Sections that are part of a state or province: which one, and roughly where.
SECTIONS: dict[str, tuple[str, float, float]] = {
    "EMA": ("US-MA", 42.2, -71.0), "WMA": ("US-MA", 42.4, -72.6),
    "ENY": ("US-NY", 42.4, -73.9), "NLI": ("US-NY", 40.8, -73.2),
    "NNY": ("US-NY", 44.3, -75.0), "WNY": ("US-NY", 42.7, -77.6),
    "NNJ": ("US-NJ", 40.8, -74.5), "SNJ": ("US-NJ", 39.7, -74.7),
    "EPA": ("US-PA", 40.8, -76.0), "WPA": ("US-PA", 40.9, -79.4),
    "NFL": ("US-FL", 30.2, -83.0), "SFL": ("US-FL", 26.4, -80.7),
    "WCF": ("US-FL", 27.9, -82.0),
    "NTX": ("US-TX", 32.7, -97.4), "STX": ("US-TX", 29.4, -97.6),
    "WTX": ("US-TX", 32.0, -102.2),
    "EWA": ("US-WA", 47.4, -118.2), "WWA": ("US-WA", 47.4, -122.4),
    "EB": ("US-CA", 37.8, -122.0), "LAX": ("US-CA", 34.3, -118.3),
    "ORG": ("US-CA", 34.6, -116.6), "SB": ("US-CA", 34.8, -120.0),
    "SCV": ("US-CA", 36.8, -121.6), "SDG": ("US-CA", 33.0, -116.7),
    "SF": ("US-CA", 38.8, -123.0), "SJV": ("US-CA", 36.6, -119.4),
    "SV": ("US-CA", 40.2, -121.8),
    "GH": ("CA-ON", 43.6, -79.6), "ONE": ("CA-ON", 45.0, -76.6),
    "ONN": ("CA-ON", 49.6, -86.0), "ONS": ("CA-ON", 43.2, -81.2),
}  # fmt: skip
SECTION_NAMES = {
    "EMA": "Eastern Massachusetts", "WMA": "Western Massachusetts",
    "ENY": "Eastern New York", "NLI": "New York City and Long Island",
    "NNY": "Northern New York", "WNY": "Western New York",
    "NNJ": "Northern New Jersey", "SNJ": "Southern New Jersey",
    "EPA": "Eastern Pennsylvania", "WPA": "Western Pennsylvania",
    "NFL": "Northern Florida", "SFL": "Southern Florida", "WCF": "West Central Florida",
    "NTX": "North Texas", "STX": "South Texas", "WTX": "West Texas",
    "EWA": "Eastern Washington", "WWA": "Western Washington",
    "EB": "East Bay", "LAX": "Los Angeles", "ORG": "Orange", "SB": "Santa Barbara",
    "SCV": "Santa Clara Valley", "SDG": "San Diego", "SF": "San Francisco",
    "SJV": "San Joaquin Valley", "SV": "Sacramento Valley",
    "GH": "Golden Horseshoe", "ONE": "Ontario East", "ONN": "Ontario North",
    "ONS": "Ontario South",
}  # fmt: skip
#: Sections and abbreviations that differ from the state or province's own code.
_CODES = {
    "MDC": "US-MD", "PAC": "US-HI", "PQ": "CA-QC", "NF": "CA-NL", "LB": "CA-NL",
    "NFLD": "CA-NL", "PEI": "CA-PE", "NWT": "CA-NT", "YUK": "CA-YT", "NUN": "CA-NU",
}  # fmt: skip
#: Sections that aren't in the 50 states or Canada.
_SECTION_ENTITIES = {"PR": "Puerto Rico", "VI": "US Virgin Islands"}
_REGION_FIELDS = ("section", "state", "spc", "prov", "qth")
#: Where "OH" or "ON" means a state or province, and not, say, an Italian one.
_AMERICAN = frozenset(
    {"United States", "Canada", "Alaska", "Hawaii", "Puerto Rico", "US Virgin Islands"}
)
#: The same goes for calls issued for these, many of them used on the mainland. If
#: they're at home their section is PAC, which here doesn't mean Hawaii.
_ISLANDS = frozenset(
    {
        "Guam", "Mariana Islands", "American Samoa", "Guantanamo Bay", "Desecheo Island",
        "Navassa Island", "Midway Island", "Wake Island", "Johnston Island", "Kure Island",
        "Baker & Howland Islands", "Palmyra & Jarvis Islands", "Swains Island",
    }
)  # fmt: skip
_GRID = re.compile(r"[A-R]{2}\d{2}([A-X]{2})?")


@dataclass(frozen=True)
class Shape:
    id: str
    name: str
    #: The map it's on: "USA" for Alaska, but French Guiana is too far from France to
    #: be on the same one, so it's a country of its own here.
    country: str
    lon: float
    lat: float
    #: Outlines and holes, in degrees.
    rings: tuple[tuple[tuple[float, float], ...], ...]


@dataclass(frozen=True)
class Atlas:
    lands: dict[str, Shape]  # by DXCC entity, more or less
    regions: dict[str, Shape]  # states and provinces, e.g. "US-OH"
    entities: dict[str, str]  # entity name -> land

    def countries(self) -> dict[str, str]:
        """Code -> name of every country that can be shown by itself, by name."""
        found = {s.id: s.name for s in self.lands.values() if s.id == s.country and s.rings}
        return dict(sorted(found.items(), key=lambda kv: kv[1]))


@lru_cache(maxsize=1)
def atlas() -> Atlas:
    """The outlines, read on first use."""
    data = json.loads(MAP_FILE.read_text(encoding="utf-8"))
    scale = data["scale"]

    def ring(flat: list[int]) -> tuple[tuple[float, float], ...]:
        out, x, y = [], 0, 0
        for dx, dy in zip(flat[::2], flat[1::2], strict=True):
            x, y = x + dx, y + dy
            out.append((x / scale, y / scale))
        return tuple(out)

    def shapes(rows: list[dict]) -> dict[str, Shape]:
        return {
            r["id"]: Shape(r["id"], r["name"], r["country"], *r["at"], tuple(map(ring, r["rings"])))
            for r in rows
        }

    lands = shapes(data["countries"])
    parts: dict[str, list[Shape]] = {}
    for shape in lands.values():
        parts.setdefault(shape.country, []).append(shape)
    for country, group in parts.items():
        if country not in DIVIDED:  # the US map has insets for Alaska and Hawaii
            _box, near = _around(group)
            for shape in group:
                if shape.id not in near and shape.id != country:
                    lands[shape.id] = replace(shape, country=shape.id)
    return Atlas(lands, shapes(data["regions"]), data["entities"])


LonLatBox = tuple[float, float, float, float]  # west, south, east, north


def _around(parts: list[Shape]) -> tuple[LonLatBox, set[str]]:
    """A box around the largest outline and those near it, and which parts are in it."""
    boxes = []
    for shape in parts:
        for ring in shape.rings:
            lons, lats = [p[0] for p in ring], [p[1] for p in ring]
            boxes.append((shape.id, min(lons), min(lats), max(lons), max(lats)))
    if not boxes:
        lon, lat = parts[0].lon, parts[0].lat
        return (lon - 1, lat - 1, lon + 1, lat + 1), {parts[0].id}
    _id, west, south, east, north = max(boxes, key=lambda b: (b[3] - b[1]) * (b[4] - b[2]))
    reach = max(2.0, east - west, north - south) * 0.6
    near = [
        b
        for b in boxes
        if b[3] > west - reach and b[1] < east + reach
        and b[4] > south - reach and b[2] < north + reach
    ]  # fmt: skip
    west, south = min(b[1] for b in near), min(b[2] for b in near)
    east, north = max(b[3] for b in near), max(b[4] for b in near)
    pad = max(0.4, 0.04 * max(east - west, north - south))
    box = west - pad, max(-90.0, south - pad), east + pad, min(90.0, north + pad)
    return box, {b[0] for b in near}


def country_box(country: str) -> LonLatBox:
    """What a country's own map covers."""
    return _around([s for s in atlas().lands.values() if s.country == country])[0]


def country_of(key: str) -> str:
    """The country whose own map shows a land or region, or "" if none does."""
    shape = atlas().regions.get(key) or atlas().lands.get(key)
    return shape.country if shape is not None and shape.country in atlas().countries() else ""


@dataclass(frozen=True)
class Place:
    """Where a station is, as far as the log tells. "" = not known."""

    #: A shape in the atlas, or "@Entity" for one too small to have an outline.
    land: str = ""
    country: str = ""
    region: str = ""  # state or province
    #: Something finer than a state: an ARRL section in a divided one, or a grid square.
    spot: str = ""
    continent: str = ""


@lru_cache(maxsize=50_000)
def _entity(call: str) -> cty.CountryInfo | None:
    return cty.lookup(call)


def region_code(value: str) -> str:
    """``OH`` / ``EPA`` / ``US-OH`` / ``QC`` -> the state or province, or ""."""
    value = value.strip().upper()
    if value in SECTIONS:
        return SECTIONS[value][0]
    if value in _CODES:
        return _CODES[value]
    regions = atlas().regions
    return next((c for c in (value, f"US-{value}", f"CA-{value}") if c in regions), "")


def grid_position(grid: str) -> tuple[float, float] | None:
    """(lat, lon) of the middle of a Maidenhead square such as ``DN71`` or ``DN71ab``."""
    grid = grid.strip().upper()
    if not _GRID.fullmatch(grid):
        return None
    lon = (ord(grid[0]) - 65) * 20 - 180 + int(grid[2]) * 2
    lat = (ord(grid[1]) - 65) * 10 - 90 + int(grid[3])
    if len(grid) == 6:
        return lat + (ord(grid[5]) - 64.5) / 24, lon + (ord(grid[4]) - 64.5) / 12
    return lat + 0.5, lon + 1.0


@lru_cache(maxsize=50_000)
def _place(call: str, given: tuple[tuple[str, str], ...], grid: str) -> Place:
    info = _entity(call)
    if info is None:
        return Place()
    entity, region, spot = info.entity, "", ""
    if entity in _AMERICAN or entity in _ISLANDS:
        for name, value in given:
            if value == "PAC" and entity in _ISLANDS:
                break
            if name == "section" and value in _SECTION_ENTITIES:
                entity = _SECTION_ENTITIES[value]
                break
            region = region_code(value)
            if region:
                if name == "section" and value in SECTIONS:
                    spot = value
                break
        if not region and entity in ("Alaska", "Hawaii"):
            region = {"Alaska": "US-AK", "Hawaii": "US-HI"}[entity]
        if not region and entity == "Canada":
            # The territories share a section, but have prefixes of their own.
            region = {"VE8": "CA-NT", "VY1": "CA-YT", "VY0": "CA-NU"}.get(cty.wpx_prefix(call), "")
    if region:  # what they sent beats where their call was issued
        entity = {"US-AK": "Alaska", "US-HI": "Hawaii"}.get(
            region, "United States" if region.startswith("US-") else "Canada"
        )
    if grid_position(grid) is not None:
        spot = grid[:4]
    continent = info.continent
    if region:
        continent = "OC" if region == "US-HI" else "NA"
    elif entity != info.entity:
        continent = "NA"  # Puerto Rico or the Virgin Islands, by section
    land = atlas().entities.get(entity)
    if land is None:
        return Place(f"@{entity}", "", region, spot, continent)
    return Place(land, atlas().lands[land].country, region, spot, continent)


def place_of(qso: QSO) -> Place:
    got = qso.exchange_rcvd
    given = tuple(
        (name, value.strip().upper()) for name in _REGION_FIELDS if (value := got.get(name, ""))
    )
    return _place(qso.call.upper(), given, got.get("grid", "").strip().upper())


@lru_cache(maxsize=1)
def _entity_positions() -> dict[str, tuple[float, float]]:
    return {i.entity: (i.lat, i.lon) for i in cty.bundled_table().entities()}


@lru_cache(maxsize=1)
def continents() -> dict[str, str]:
    """Which continent each land and region is on. Those shared by two (Russia,
    Turkey) count as both, e.g. "EU AS"."""
    out: dict[str, str] = {}
    found = {i.entity: i.continent for i in cty.bundled_table().entities()}
    for entity, land in atlas().entities.items():
        on = found.get(entity, "")
        if on not in out.get(land, ""):
            out[land] = f"{out.get(land, '')} {on}".strip()
    return {**out, **{r: "OC" if r == "US-HI" else "NA" for r in atlas().regions}}


def position(key: str) -> tuple[float, float] | None:
    """(lat, lon) to put a dot for a land, region, section or grid square."""
    if key.startswith("@"):
        return _entity_positions().get(key[1:])
    if key in SECTIONS:
        return SECTIONS[key][1:]
    shape = atlas().regions.get(key) or atlas().lands.get(key)
    return (shape.lat, shape.lon) if shape is not None else grid_position(key)


def name_of(key: str) -> str:
    """What to call a land, region, section or grid square."""
    if key.startswith("@"):
        return key[1:]
    shape = atlas().regions.get(key) or atlas().lands.get(key)
    if shape is not None:
        return shape.name
    if key in SECTION_NAMES:
        return f"{SECTION_NAMES[key]} ({key} section)"
    return f"{key} section" if key in ARRL_SECTIONS else key
