"""Build ``src/partyhams/core/data/map.json``, the outlines behind the map panels.

    python scripts/build_map_data.py ne_50m_admin_0_countries.geojson \
        ne_50m_admin_1_states_provinces_lakes.geojson

The two inputs are Natural Earth's 1:50m countries and states/provinces (public
domain), from https://github.com/nvkelso/natural-earth-vector/tree/master/geojson.
They are only needed to rebuild the file; the app ships the result.

Borders are simplified arc by arc, where an arc is a stretch between points at which
the neighbours change. Both sides of a border therefore lose the same points, and no
gaps open between countries.
"""

from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from partyhams.core import cty  # noqa: E402

OUT = ROOT / "src" / "partyhams" / "core" / "data" / "map.json"
SCALE = 100  # stored in hundredths of a degree
TOLERANCE = 0.03  # degrees
#: Countries whose states or provinces a log can tell us (ARRL sections, state fields).
DIVIDED = ("USA", "CAN")
#: DXCC entities whose country-file position lands in the wrong outline: the right one,
#: or None for those too small to have one (they're drawn as a dot).
ENTITY_FIXES: dict[str, str | None] = {
    "Monaco": "MCO", "Vatican City": "VAT", "Sint Maarten": "SXM", "Macao": "MAC",
    "British Virgin Islands": "VGB", "Western Sahara": "SAH", "South Cook Islands": "COK",
    "Marshall Islands": "MHL", "Pitcairn Island": "PCN",
    "Navassa Island": None, "Gibraltar": None, "Ceuta & Melilla": None,
    "Guantanamo Bay": None, "UK Base Areas on Cyprus": None, "Market Reef": None,
    "St. Paul Island": None, "United Nations HQ": None, "ITU HQ": None,
    "Vienna Intl Ctr (not DXCC)": None, "Mount Athos": None, "Conway Reef": None,
    "Temotu Province": None,
}  # fmt: skip
#: How far outside an outline an entity's position may be: country-file positions are
#: rough, and the outlines leave out small islands.
NEAR_DEG = 0.6

Point = tuple[float, float]


def polygons_of(geometry: dict) -> list[list[list[Point]]]:
    """Each polygon as its rings: the outside first, then any holes."""
    polygons = geometry["coordinates"]
    if geometry["type"] == "Polygon":
        polygons = [polygons]
    out = []
    for polygon in polygons:
        rings = []
        for ring in polygon:
            points = [(round(x, 4), round(y, 4)) for x, y, *_ in ring]
            clean = [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]
            if clean[0] == clean[-1]:
                clean.pop()
            if len(clean) >= 3:
                rings.append(clean)
        if rings:
            out.append(rings)
    return out


def area(ring: list[Point]) -> float:
    pairs = zip(ring, [*ring[1:], ring[0]], strict=True)
    flat = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in pairs) / 2
    return abs(flat) * math.cos(math.radians(ring[0][1]))


def simplify(arc: list[Point]) -> list[Point]:
    """Douglas-Peucker, the same whichever way the arc runs."""
    if len(arc) < 3:
        return arc
    if arc[0] > arc[-1]:
        return simplify(arc[::-1])[::-1]
    keep = {0, len(arc) - 1}
    todo = [(0, len(arc) - 1)]
    while todo:
        a, b = todo.pop()
        (ax, ay), (bx, by) = arc[a], arc[b]
        length = math.hypot(bx - ax, by - ay)
        worst, at = 0.0, None
        for i in range(a + 1, b):
            x, y = arc[i]
            if length:
                d = abs((bx - ax) * (ay - y) - (ax - x) * (by - ay)) / length
            else:
                d = math.hypot(x - ax, y - ay)
            if d > worst:
                worst, at = d, i
        if at is not None and worst > TOLERANCE:
            keep.add(at)
            todo += [(a, at), (at, b)]
    return [arc[i] for i in sorted(keep)]


def shrink(features: dict[str, list[list[Point]]]) -> dict[str, list[list[int]]]:
    neighbours: dict[Point, set[Point]] = defaultdict(set)
    for rings in features.values():
        for ring in rings:
            for i, p in enumerate(ring):
                neighbours[p] |= {ring[i - 1], ring[(i + 1) % len(ring)]}
    out: dict[str, list[list[int]]] = {}
    for key, rings in features.items():
        out[key] = []
        for ring in rings:
            corners = [i for i, p in enumerate(ring) if len(neighbours[p]) > 2]
            if not corners:  # an island: split it at its ends
                first = min(range(len(ring)), key=lambda i: ring[i])
                corners = sorted({first, max(range(len(ring)), key=lambda i: ring[i])})
            ring = ring[corners[0] :] + ring[: corners[0]]
            cuts = [c - corners[0] for c in corners] + [len(ring)]
            closed = [*ring, ring[0]]
            points: list[Point] = []
            for a, b in zip(cuts, cuts[1:], strict=False):
                points += simplify(closed[a : b + 1])[:-1]
            grid = [(round(x * SCALE), round(y * SCALE)) for x, y in points]
            grid = [p for i, p in enumerate(grid) if p != grid[i - 1]]
            if len(grid) < 3:
                continue
            flat, px, py = [], 0, 0
            for x, y in grid:  # each point as the step from the one before
                flat += [x - px, y - py]
                px, py = x, y
            out[key].append(flat)
    return out


def inside(point: Point, rings: list[list[Point]]) -> bool:
    x, y = point
    hit = False
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, [*ring[1:], ring[0]], strict=True):
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                hit = not hit
    return hit


def distance(point: Point, rings: list[list[Point]]) -> float:
    squeeze = math.cos(math.radians(point[1]))
    return min(
        math.hypot((x - point[0]) * squeeze, y - point[1]) for ring in rings for x, y in ring
    )


def split_by_entity(
    polygons: list[list[list[Point]]], entities: dict[str, Point]
) -> tuple[list[list[int]], dict[str, int]]:
    """Share a country's polygons out among its DXCC entities, so that Alaska or
    Corsica is an outline of its own. Entities on one island stay together.

    Returns the polygons of each part, and each entity's part.
    """
    home = {}
    for name, at in entities.items():
        within = [i for i, rings in enumerate(polygons) if inside(at, rings)]
        home[name] = (
            within[0]
            if within
            else min(range(len(polygons)), key=lambda i: distance(at, polygons[i]))
        )
    homes = sorted(set(home.values()), key=lambda i: -area(polygons[i][0]))
    if not homes:
        return [list(range(len(polygons)))], {}
    parts = [[i] for i in homes]
    for i, rings in enumerate(polygons):
        if i not in homes:  # the rest go with whichever is closest
            near = min(
                range(len(homes)),
                key=lambda h: min(distance(p, polygons[homes[h]]) for p in rings[0][::20]),
            )
            parts[near].append(i)
    return parts, {name: homes.index(i) for name, i in home.items()}


def main(countries_path: str, regions_path: str) -> None:
    countries, props = {}, {}
    for f in json.loads(Path(countries_path).read_text())["features"]:
        key = f["properties"]["ADM0_A3"]
        countries[key], props[key] = polygons_of(f["geometry"]), f["properties"]

    members: dict[str, dict[str, Point]] = defaultdict(dict)
    dots = []
    flat = {k: [ring for rings in polygons for ring in rings] for k, polygons in countries.items()}
    for info in cty.bundled_table().entities():
        here = (info.lon, info.lat)
        if info.entity in ENTITY_FIXES:
            key = ENTITY_FIXES[info.entity]
        else:
            key = next((k for k, rings in flat.items() if inside(here, rings)), None)
            if key is None:
                gap, near = min((distance(here, rings), k) for k, rings in flat.items())
                key = near if gap <= NEAR_DEG else None
        if key is None:
            dots.append(info.entity)
        else:
            members[key][info.entity] = here

    shapes, about, entity_ids = {}, {}, {}
    for key, polygons in countries.items():
        parts, where = split_by_entity(polygons, members[key])
        for n, part in enumerate(parts):
            names = [e for e, at in where.items() if at == n]
            shape = key if n == 0 else f"{key}:{names[0]}"
            shapes[shape] = [ring for i in part for ring in polygons[i]]
            p = props[key]
            at = [round(p["LABEL_X"], 1), round(p["LABEL_Y"], 1)]
            if n or not where:
                at = [round(c, 1) for c in (members[key][names[0]] if names else at)]
            name = p["NAME_LONG"] if n == 0 else " / ".join(names)
            about[shape] = {"name": name, "at": at, "country": key}
            entity_ids.update(dict.fromkeys(names, shape))
    regions = {}
    for f in json.loads(Path(regions_path).read_text())["features"]:
        p = f["properties"]
        if p["adm0_a3"] in DIVIDED:
            key = p["iso_3166_2"]
            regions[key] = [ring for rings in polygons_of(f["geometry"]) for ring in rings]
            at = [round(p["longitude"], 1), round(p["latitude"], 1)]
            about[key] = {"name": p["name"], "at": at, "country": p["adm0_a3"]}

    def pack(rings: dict[str, list[list[Point]]]) -> list[dict]:
        small = shrink(rings)
        return [{"id": k, **about[k], "rings": small[k]} for k in rings]

    data = {
        "source": "Natural Earth 1:50m, public domain (naturalearthdata.com)",
        "scale": SCALE,
        "entities": entity_ids,
        "countries": pack(shapes),
        "regions": pack(regions),
    }
    text = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    OUT.write_text(text, encoding="utf-8")
    print(f"{OUT.name}: {len(text) / 1000:.0f} kB")
    print("drawn as dots:", ", ".join(dots))
    print("split:", ", ".join(f"{e}={k}" for e, k in entity_ids.items() if ":" in k))
    shared = defaultdict(list)
    for entity, shape in entity_ids.items():
        shared[shape].append(entity)
    print("sharing:", ", ".join(f"{k}={v}" for k, v in shared.items() if len(v) > 1))


if __name__ == "__main__":
    main(*sys.argv[1:])
