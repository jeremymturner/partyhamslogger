"""Pure parsers for standard ham reference files.

All parsers are network-free and operate on text, so they're trivially testable.
They're deliberately defensive: these community-maintained formats vary between
sources and versions, so we parse what's reasonable and silently skip junk.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

#: A callsign is alphanumeric with optional ``/`` portable/secondary markers,
#: and always contains at least one digit — which conveniently rejects CSV
#: headers ("Call", "Date") and prose tokens that aren't real callsigns.
_CALL_RE = re.compile(r"^(?=[A-Z0-9/]*[0-9])[A-Z0-9]+(?:/[A-Z0-9]+)*$")

#: Which N1MM call-history columns can feed each of our exchange fields, best
#: first. N1MM has a fixed set of column names and every contest picks from it, so
#: e.g. ``Exch1`` is the class in a Field Day file but the member number in a CWT
#: one. A column named exactly like our field always wins. Zones are left out on
#: purpose: CQ and ITU zones share our ``zone`` field but not an N1MM column.
_HISTORY_COLUMNS: dict[str, tuple[str, ...]] = {
    "section": ("sect",),
    "class": ("exch1",),
    "member": ("exch1", "sect"),  # CWT: N1MM reads the number from either
    "spc": ("state", "sect", "exch1"),
    "state": ("state", "sect"),
    "qth": ("state", "exch1", "sect"),
    "county": ("exch1", "state", "sect"),
    "check": ("ck",),
    "grid": ("loc1",),
}

#: N1MM's fixed column order, used by files with no ``!!Order!!`` line.
_N1MM_DEFAULT_ORDER = (
    "call,name,loc1,loc2,sect,state,ck,birthdate,exch1,misc,power,cqzone,ituzone,usertext"
).split(",")


def _clean_lines(text: str) -> list[str]:
    """Yield stripped, non-blank, non-comment lines (``#`` starts a comment)."""
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            out.append(line)
    return out


def parse_scp(text: str) -> set[str]:
    """Parse a super-check-partial file (e.g. ``MASTER.SCP``).

    Format: one callsign per line; blank lines and ``#`` comments ignored.
    Returns an uppercased set of valid-looking callsigns.
    """
    calls: set[str] = set()
    for line in _clean_lines(text):
        # A real SCP line is a single bare callsign; lines with internal spaces
        # (prose, junk) are not callsigns and are skipped.
        if len(line.split()) != 1:
            continue
        token = line.upper()
        if _CALL_RE.match(token):
            calls.add(token)
    return calls


def parse_user_list(text: str, column: int = 0) -> set[str]:
    """Parse a LoTW / eQSL / QRZ user list (callsign per line, or CSV).

    ``column`` selects which comma-separated field holds the call (default the
    first). Whitespace-only and comment lines are skipped; calls are uppercased.
    """
    calls: set[str] = set()
    for line in _clean_lines(text):
        parts = [p.strip() for p in line.split(",")] if "," in line else [line]
        if column >= len(parts):
            continue
        token = parts[column].split()[0].upper() if parts[column] else ""
        if _CALL_RE.match(token):
            calls.add(token)
    return calls


def parse_city_dat(text: str) -> dict[str, dict[str, str]]:
    """Parse an AK1A/CT ``city.dat``-style prefix→QTH table.

    The canonical record is comma-separated: ``prefix,name,state,section`` (some
    sources append a county or other trailing fields, which we ignore). We also
    tolerate whitespace-delimited rows. The key is the uppercased prefix/call;
    the value is a dict with whichever of ``name``/``state``/``section`` exist.
    Junk lines (no usable prefix) are skipped.
    """
    table: dict[str, dict[str, str]] = {}
    for line in _clean_lines(text):
        parts = [p.strip() for p in line.split(",")] if "," in line else line.split()
        parts = [p for p in parts if p]
        if not parts:
            continue
        prefix = parts[0].upper()
        if not _CALL_RE.match(prefix):
            continue
        record: dict[str, str] = {}
        for key, idx in (("name", 1), ("state", 2), ("section", 3)):
            if idx < len(parts) and parts[idx]:
                record[key] = parts[idx]
        table[prefix] = record
    return table


def _split_cells(line: str) -> list[str]:
    """Split a row on commas, or on semicolons if it has no commas."""
    return [c.strip() for c in line.split("," if "," in line else ";")]


def parse_call_history(
    text: str,
    fields: Iterable[str],
    aliases: dict[str, str] | None = None,
) -> dict[str, dict[str, str]]:
    """Parse a call-history file into a ``{CALL: {exchange_field: value}}`` map.

    Three layouts are auto-detected:

    * **N1MM Call History** — a header line ``!!Order!!,Call,Sect,…`` declares the
      column order; ``#`` comments and blank lines are ignored; data rows follow.
    * **Simple CSV** — the first non-comment line is a header naming the columns,
      one of which must be ``Call``.
    * **N1MM without a header** — rows in N1MM's default column order.

    Cells may be separated by commas or semicolons. Column names are matched
    case-insensitively against ``fields`` (the active contest's exchange field
    names, e.g. ``{"class", "section"}``), then through :data:`_HISTORY_COLUMNS`;
    ``aliases`` adds extra ``column -> field`` names. Each row uses the first
    candidate column that has a value, and no column fills two fields. Calls are
    uppercased and entries carrying no recognized exchange values are dropped — so
    importing a file for the wrong contest yields nothing rather than bad data.
    """
    lines = _clean_lines(text.lstrip("\ufeff"))
    if not lines:
        return {}

    # Header: an explicit N1MM !!Order!! line wins; otherwise the first line if it
    # names a Call column; otherwise assume N1MM's default order.
    cols = [c.lower() for c in _split_cells(lines[0])]
    body = lines[1:]
    for i, line in enumerate(lines):
        if line.lower().startswith("!!order!!"):
            cols = [c.lower() for c in _split_cells(line)[1:]]
            body = lines[i + 1 :]
            break
    else:
        if "call" not in cols:
            cols, body = _N1MM_DEFAULT_ORDER, lines
    if "call" not in cols:
        return {}
    call_idx = cols.index("call")

    # Each exchange field's source columns, in order of preference.
    extra = {c.lower(): f.lower() for c, f in (aliases or {}).items()}
    sources: dict[str, list[int]] = {}
    for field in fields:
        key = field.lower()
        names = [key, *(c for c, f in extra.items() if f == key), *_HISTORY_COLUMNS.get(key, ())]
        sources[field] = [cols.index(n) for n in dict.fromkeys(names) if n in cols]

    out: dict[str, dict[str, str]] = {}
    for line in body:
        parts = _split_cells(line)
        if call_idx >= len(parts) or not parts[call_idx]:
            continue
        call = parts[call_idx].split()[0].upper()
        if not _CALL_RE.match(call):
            continue  # junk, or an N1MM !!directive!! line
        record: dict[str, str] = {}
        used = {call_idx}
        for field, indexes in sources.items():
            for i in indexes:
                # N1MM exports an empty CK as -1.
                if i not in used and i < len(parts) and parts[i] not in ("", "-1"):
                    record[field] = parts[i]
                    used.add(i)
                    break
        if record:
            out[call] = record
    return out
