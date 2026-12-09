"""Rebuild ``src/partyhams/core/data/cty.dat`` from a cty.json country table.

The bundled country file is in AD1C's ``cty.dat`` format (country-files.com) so
it can also be replaced by a fresh download of the real thing. This script
regenerates it from the JSON form of the same table that not1mm ships
(``not1mm/data/cty.json``: ``{prefix_or_call: {entity, cq, itu, continent,
lat, long, tz, primary_pfx, exact_match}}``), which is how the bundled copy was
produced.

Usage::

    python scripts/cty_json_to_dat.py path/to/cty.json src/partyhams/core/data/cty.dat
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict


def convert(table: dict) -> str:
    rows = {k: v for k, v in table.items() if isinstance(v, dict)}
    by_entity: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for key, info in rows.items():
        by_entity[info["primary_pfx"]].append((key, info))

    out: list[str] = []
    for primary, items in by_entity.items():
        # Entity defaults: the row keyed by the primary prefix, else the most common.
        base = next((i for k, i in items if k == primary and not i["exact_match"]), None)
        if base is None:
            common = Counter((i["cq"], i["itu"], i["continent"]) for _, i in items).most_common(1)
            cq, itu, cont = common[0][0]
            base = next(
                i for _, i in items if (i["cq"], i["itu"], i["continent"]) == (cq, itu, cont)
            )
        name = base["entity"].replace(":", " ")
        out.append(
            f"{name}:{base['cq']:>5}:{base['itu']:>5}:{base['continent']:>5}:"
            f"{base['lat']:>9.2f}:{base['long']:>10.2f}:{base['tz']:>9.1f}:  {primary}:"
        )
        tokens: list[str] = []
        for key, info in sorted(items, key=lambda t: (t[1]["exact_match"], t[0])):
            tok = ("=" if info["exact_match"] else "") + key
            if info["cq"] != base["cq"]:
                tok += f"({info['cq']})"
            if info["itu"] != base["itu"]:
                tok += f"[{info['itu']}]"
            if info["continent"] != base["continent"]:
                tok += f"{{{info['continent']}}}"
            tokens.append(tok)
        lines, cur = [], "    "
        for i, tok in enumerate(tokens):
            piece = tok + ("," if i < len(tokens) - 1 else ";")
            if len(cur) + len(piece) > 76 and cur.strip():
                lines.append(cur)
                cur = "    "
            cur += piece
        lines.append(cur)
        out.extend(lines)
    return "\n".join(out) + "\n"


def main() -> None:
    src, dst = sys.argv[1], sys.argv[2]
    with open(src, encoding="utf-8") as fh:
        table = json.load(fh)
    with open(dst, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(convert(table))


if __name__ == "__main__":
    main()
