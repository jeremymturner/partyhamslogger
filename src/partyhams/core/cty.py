"""DXCC country lookup from an AD1C ``cty.dat`` country file.

Contest scoring often depends on where the other station is: its DXCC entity,
continent, and CQ/ITU zone (CQ WW points, ARRL DX W/VE-vs-DX, country
multipliers). This module resolves a callsign to that information.

A copy of the country file ships with the app (``core/data/cty.dat``, AD1C's
format from country-files.com, so a fresher download can replace it). Lookup
follows the usual rules: exact-call entries (``=CALL``) win; otherwise portable
designators are resolved (``VP2E/W1AW`` → ``VP2E``, ``W1AW/KH6`` → ``KH6``,
``/P``, ``/QRP`` and the like are ignored) and the longest matching prefix wins.

Pure Python, no Qt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

BUNDLED_CTY = Path(__file__).parent / "data" / "cty.dat"

# Portable suffixes that never denote a different location.
_IGNORED_SUFFIXES = frozenset(
    {"P", "M", "QRP", "QRPP", "A", "B", "J", "LH", "LGT", "R", "T", "TR", "AE", "AG", "KT"}
)
# Maritime/aeronautical mobile: not in any DXCC entity.
_NO_ENTITY_SUFFIXES = frozenset({"MM", "AM"})

_OVERRIDE = re.compile(r"\((\d+)\)|\[(\d+)\]|\{(\w+)\}|<[^>]*>|~[^~]*~")


@dataclass(frozen=True)
class CountryInfo:
    """Where a callsign is, per the country file."""

    entity: str  # e.g. "United States"
    primary_prefix: str  # DXCC primary prefix, e.g. "K"
    continent: str  # NA SA EU AF AS OC AN
    cq_zone: int
    itu_zone: int
    #: Roughly the middle of the entity, in degrees (north and east positive).
    lat: float = 0.0
    lon: float = 0.0


class CountryTable:
    """A parsed country file: prefix and exact-call tables."""

    def __init__(self, text: str) -> None:
        self._prefixes: dict[str, CountryInfo] = {}
        self._exact: dict[str, CountryInfo] = {}
        self._max_len = 0
        self._entities: list[CountryInfo] = []
        self._parse(text)

    def _parse(self, text: str) -> None:
        base: CountryInfo | None = None
        body: list[str] = []
        for raw in text.splitlines():
            if not raw.strip():
                continue
            if not raw[0].isspace():  # entity header line
                parts = [p.strip() for p in raw.split(":")]
                if len(parts) < 8:
                    continue
                base = CountryInfo(
                    entity=parts[0],
                    primary_prefix=parts[7].lstrip("*"),
                    continent=parts[3],
                    cq_zone=int(parts[1]),
                    itu_zone=int(parts[2]),
                    lat=float(parts[4]),
                    lon=-float(parts[5]),  # the file counts west as positive
                )
                self._entities.append(base)
                body = []
                continue
            if base is None:
                continue
            body.append(raw.strip())
            if raw.rstrip().endswith(";"):
                self._add_tokens(base, "".join(body).rstrip(";"))
                body = []

    def _add_tokens(self, base: CountryInfo, joined: str) -> None:
        for token in joined.split(","):
            token = token.strip()
            if not token:
                continue
            exact = token.startswith("=")
            if exact:
                token = token[1:]
            cq, itu, cont = base.cq_zone, base.itu_zone, base.continent
            for m in _OVERRIDE.finditer(token):
                if m.group(1):
                    cq = int(m.group(1))
                elif m.group(2):
                    itu = int(m.group(2))
                elif m.group(3):
                    cont = m.group(3)
            key = _OVERRIDE.sub("", token).upper()
            info = replace(base, continent=cont, cq_zone=cq, itu_zone=itu)
            if exact:
                self._exact[key] = info
            else:
                self._prefixes[key] = info
                self._max_len = max(self._max_len, len(key))

    def __len__(self) -> int:
        return len(self._prefixes) + len(self._exact)

    def entities(self) -> list[CountryInfo]:
        """Every entity in the file, with its own zones and position."""
        return list(self._entities)

    def lookup(self, call: str) -> CountryInfo | None:
        """Resolve ``call`` to its country info, or ``None`` if unknown / maritime."""
        call = (call or "").strip().upper()
        if not call:
            return None
        if call in self._exact:
            return self._exact[call]
        parts = [p for p in call.split("/") if p]
        if not parts:
            return None
        if parts[-1] in _NO_ENTITY_SUFFIXES:
            return None
        parts = [p for p in parts if p not in _IGNORED_SUFFIXES] or parts[:1]
        if len(parts) == 1:
            if parts[0] in self._exact:
                return self._exact[parts[0]]
            return self._longest_prefix(parts[0])
        # Two (or more) pieces: one is the home call, another a location prefix
        # (KH6, VP2E) or a bare call-area digit (W1AW/4).
        home, others = _split_portable(parts)
        if home in self._exact:
            return self._exact[home]
        for other in others:
            if other.isdigit():
                continue  # call-area change within the same entity
            hit = self._longest_prefix(other)
            if hit is not None:
                return hit
        return self._longest_prefix(home)

    def _longest_prefix(self, text: str) -> CountryInfo | None:
        for n in range(min(len(text), self._max_len), 0, -1):
            hit = self._prefixes.get(text[:n])
            if hit is not None:
                return hit
        return None


@lru_cache(maxsize=1)
def bundled_table() -> CountryTable:
    """The country table shipped with the app (parsed once, on first use)."""
    return CountryTable(BUNDLED_CTY.read_text(encoding="utf-8"))


def lookup(call: str) -> CountryInfo | None:
    """Look ``call`` up in the bundled country file."""
    return bundled_table().lookup(call)


def wpx_prefix(call: str) -> str:
    """The CQ WPX prefix of a callsign (letters/numerals up to the last digit).

    ``W1AW`` → ``W1``; ``KH6/W1AW`` → ``KH6``; ``W1AW/4`` → ``W4``; ``RAEM`` →
    ``RA0`` (no digit: first two letters + ``0``); ``/P`` etc. are ignored.
    """
    call = (call or "").strip().upper()
    parts = [p for p in call.split("/") if p and p not in _IGNORED_SUFFIXES | _NO_ENTITY_SUFFIXES]
    if not parts:
        return ""
    home, others = _split_portable(parts)
    if others:
        other = min(others, key=len)
        if other.isdigit():
            pfx = _wpx_of(home)
            return (pfx[:-1] if pfx and pfx[-1].isdigit() else pfx) + other
        return other if any(c.isdigit() for c in other) else other + "0"
    return _wpx_of(home)


def _split_portable(parts: list[str]) -> tuple[str, list[str]]:
    """Split ``CALL/X`` pieces into (home call, other pieces).

    The longest piece is the home call; on a tie (``VP2E/W1AW``) the prefix-first
    form is assumed, so the last piece is the home call.
    """
    longest = max(len(p) for p in parts)
    home_idx = max(i for i, p in enumerate(parts) if len(p) == longest)
    return parts[home_idx], [p for i, p in enumerate(parts) if i != home_idx]


def _wpx_of(call: str) -> str:
    m = re.match(r"^(.*\d)\D*$", call)
    if m is None:
        return call[:2] + "0"
    return m.group(1)
