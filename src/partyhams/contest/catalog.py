"""The contest catalog: dozens of contests defined as data, run by one engine.

Each entry in ``contest/data/catalog.json`` declares a contest's exchange, legal
bands and modes, dupe rule, per-QSO points, multipliers, and score formula in a
small rule vocabulary (see ``docs/CONTEST_CATALOG.md``). :class:`CatalogContest`
interprets an entry, so adding a contest is a JSON edit, not new code.

The entries were ported from the contest plugins of **not1mm** by Michael Bridak
K6GTE (https://github.com/mbridak/not1mm, GPL-3.0), translated into this
vocabulary. Where a plugin's rule couldn't be expressed exactly, the entry is
flagged ``approximate`` with a note, and the UI says so.

Country-dependent rules (continents, DXCC entities, zones) resolve the worked
station — and this station — through :mod:`partyhams.core.cty`.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

from partyhams.contest.base import (
    SP_QRL,
    ContestConfig,
    ContestDefinition,
    ExchangeField,
    Macro,
    ScoreSummary,
)
from partyhams.contest.registry import register
from partyhams.core import cty
from partyhams.core.models import BANDS, QSO, ModeGroup

CATALOG_PATH = Path(__file__).parent / "data" / "catalog.json"

#: The activity ``kind`` the log dialog groups catalog contests under.
KIND_CONTEST = "contest"

_MODE_KEYS = {ModeGroup.CW: "CW", ModeGroup.PHONE: "PHONE", ModeGroup.DIGITAL: "DIGITAL"}
_CABRILLO_MODE = {ModeGroup.CW: "CW", ModeGroup.PHONE: "PH", ModeGroup.DIGITAL: "RY"}
_ALL_BANDS = [b.label for b in BANDS]
_PORTABLE_SUFFIXES = ("/P", "/M", "/MM", "/AM")


def is_portable(call: str) -> bool:
    """True for a portable / mobile call (``/P``, ``/M``, ``/MM``, ``/AM``)."""
    return (call or "").strip().upper().endswith(_PORTABLE_SUFFIXES)


# --------------------------------------------------------------------------- #
# Rule evaluation
# --------------------------------------------------------------------------- #
class _Ctx:
    """Everything a condition or points rule may look at for one QSO."""

    def __init__(
        self, qso: QSO, me: cty.CountryInfo | None, sent: dict[str, str], my_call: str = ""
    ) -> None:
        self.qso = qso
        self.me = me
        self.them = cty.lookup(qso.call)
        self.sent = sent
        self.my_call = my_call
        self.mode = _MODE_KEYS[qso.mode_group]
        self.band = qso.band_label

    def field(self, name: str) -> str:
        return (self.qso.exchange_rcvd.get(name) or "").strip().upper()


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list | tuple | set):
        return [str(v).upper() for v in value]
    return [str(value).upper()]


def _check(cond: dict | None, ctx: _Ctx) -> bool:
    """Evaluate a catalog condition object (all keys must hold)."""
    if not cond:
        return True
    for key, want in cond.items():
        if key == "same_country":
            same = (
                ctx.me is not None
                and ctx.them is not None
                and (ctx.me.primary_prefix == ctx.them.primary_prefix)
            )
            if same != bool(want):
                return False
        elif key == "same_continent":
            same = (
                ctx.me is not None
                and ctx.them is not None
                and (ctx.me.continent == ctx.them.continent)
            )
            if same != bool(want):
                return False
        elif key == "my_continent":
            if ctx.me is None or ctx.me.continent.upper() not in _as_list(want):
                return False
        elif key == "their_continent":
            if ctx.them is None or ctx.them.continent.upper() not in _as_list(want):
                return False
        elif key == "my_country":
            if ctx.me is None or ctx.me.primary_prefix.upper() not in _as_list(want):
                return False
        elif key == "their_country":
            if ctx.them is None or ctx.them.primary_prefix.upper() not in _as_list(want):
                return False
        elif key == "their_portable":
            if is_portable(ctx.qso.call) != bool(want):
                return False
        elif key == "my_portable":
            if is_portable(ctx.my_call) != bool(want):
                return False
        elif key == "mode":
            if ctx.mode not in _as_list(want):
                return False
        elif key == "band":
            if ctx.band.upper() not in _as_list(want):
                return False
        elif key == "field_present":
            if not ctx.field(str(want)):
                return False
        elif key == "field_numeric":
            if not ctx.field(str(want)).isdigit():
                return False
        elif key == "field_in":
            if ctx.field(str(want["field"])) not in _as_list(want.get("values")):
                return False
        elif key == "my_field_in":
            mine = str(ctx.sent.get(str(want["field"]), "")).strip().upper()
            if mine not in _as_list(want.get("values")):
                return False
        elif key == "not":
            if _check(want, ctx):
                return False
        elif key == "any":
            if not any(_check(c, ctx) for c in want):
                return False
        else:
            raise ValueError(f"unknown catalog condition: {key}")
    return True


def _points(rule: Any, ctx: _Ctx) -> int:
    """Evaluate a catalog points rule for one QSO."""
    if rule is None:
        return 1
    if isinstance(rule, int | float):
        return int(rule)
    if "fixed" in rule:
        return int(rule["fixed"])
    if "by_mode" in rule:
        return int(rule["by_mode"].get(ctx.mode, rule["by_mode"].get("default", 1)))
    if "by_band" in rule:
        return int(rule["by_band"].get(ctx.band, rule["by_band"].get("default", 1)))
    if "cases" in rule:
        for case in rule["cases"]:
            if _check(case.get("when"), ctx):
                return _points(case.get("points", 1), ctx)
        return _points(rule.get("default", 0), ctx)
    if "distance" in rule:
        spec = rule["distance"]
        mine = ctx.sent.get(spec.get("my_grid_field", "grid"), "")
        km = grid_distance_km(mine, ctx.field(spec.get("their_grid_field", "grid")))
        if km is None:
            return int(spec.get("base", 1))
        if "per_km" in spec:
            return int(spec.get("base", 0)) + int(km * float(spec["per_km"]))
        return int(spec.get("base", 1)) + int(km // float(spec.get("divisor_km", 500)))
    if "field_value" in rule:
        spec = rule["field_value"]
        raw = ctx.field(spec["field"])
        return int(raw) if raw.isdigit() else int(spec.get("default", 1))
    raise ValueError(f"unknown catalog points rule: {rule}")


def _transform(value: str, how: str | None) -> str:
    if not how:
        return value
    if how == "grid4":
        return value[:4]
    if how == "numeric":
        return value.lstrip("0") or ("0" if value else "")
    if how == "first2":
        return value[:2]
    if how == "first1":
        return value[:1]
    raise ValueError(f"unknown catalog transform: {how}")


def grid_to_latlon(grid: str) -> tuple[float, float] | None:
    """Center of a 4- or 6-character Maidenhead locator, or ``None`` if invalid."""
    g = (grid or "").strip().upper()
    if not re.fullmatch(r"[A-R]{2}[0-9]{2}([A-X]{2})?", g):
        return None
    lon = (ord(g[0]) - 65) * 20 - 180 + int(g[2]) * 2
    lat = (ord(g[1]) - 65) * 10 - 90 + int(g[3])
    if len(g) == 6:
        lon += (ord(g[4]) - 65) * (2 / 24) + (1 / 24)
        lat += (ord(g[5]) - 65) * (1 / 24) + (1 / 48)
    else:
        lon += 1
        lat += 0.5
    return lat, lon


def grid_distance_km(a: str, b: str) -> float | None:
    """Great-circle distance between two locators, or ``None`` if either is bad."""
    pa, pb = grid_to_latlon(a), grid_to_latlon(b)
    if pa is None or pb is None:
        return None
    lat1, lon1, lat2, lon2 = map(math.radians, (*pa, *pb))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


# --------------------------------------------------------------------------- #
# The engine
# --------------------------------------------------------------------------- #
class CatalogContest(ContestDefinition):
    """A contest interpreted from one catalog entry (set as ``spec`` on a subclass)."""

    spec: dict[str, Any] = {}
    kind = KIND_CONTEST

    def __init__(self) -> None:
        self._config = ContestConfig()
        self._me: cty.CountryInfo | None = None

    # --- binding ---
    def bind(self, config: ContestConfig) -> None:
        self._config = config
        self._me = cty.lookup(config.my_call)

    # --- descriptive ---
    @property
    def summary(self) -> str:
        return str(self.spec.get("summary") or "")

    @property
    def approximate(self) -> bool:
        return bool(self.spec.get("approximate"))

    @property
    def approx_note(self) -> str:
        return str(self.spec.get("approx_note") or "")

    @property
    def rules_url(self) -> str:
        return str(self.spec.get("rules_url") or "")

    @property
    def exchange_hint(self) -> str:
        return str(self.spec.get("hint") or "")

    @property
    def sends_serial(self) -> bool:
        return bool(self.spec.get("serial"))

    def modes(self) -> set[ModeGroup]:
        names = self.spec.get("modes") or ["CW", "PHONE", "DIGITAL"]
        return {ModeGroup(n) for n in names}

    # --- F-key macros ---
    def default_macros(self) -> dict[str, list[Macro]]:
        """Default F-keys built from this contest's own data.

        The CQ uses the entry's ``cq`` word (``"CQ TEST"`` unless the contest
        has its own, e.g. ``"CQ SS"``). The exchange key sends what this contest
        exchanges: ``5NN`` only when RST is part of it, then ``{EXCH}`` (our fixed
        fields, plus the serial number in serial contests). The Run exchange
        leads with their call, since ESM's Enter sends only F2 in Run. An entry
        may override any key with ``"macros": {"CW.RUN": {"2": ["Exch", "…"]}}``.
        Operators edit these per contest in the macro editor; their edits are
        saved separately and win over these defaults.
        """
        word = str(self.spec.get("cq") or "TEST").upper()
        rst = "5NN " if self.spec.get("rst", True) else ""
        nr = "NR?" if self.sends_serial else "EXCH?"
        cw_run = [
            ("CQ", f"CQ {word} {{MYCALL}} {{MYCALL}} {word}"),
            ("Exch", f"{rst}{{EXCH}}"),  # ESM sends F5 (his call) first
            ("TU", "TU {MYCALL} {LOG}"),
            ("MyCall", "{MYCALL}"),
            ("HisCall", "{CALL}"),
            ("QSO B4", "QSO B4"),  # N1MM standard F6: tell a dupe we've worked
            ("", ""),
            ("Agn?", "AGN?"),
            (nr.rstrip("?").title() + "?", nr),
            ("Call?", "CL?"),
            ("", ""),
            ("Wipe", "{WIPE}"),
        ]
        cw_sp = list(cw_run)
        cw_sp[0] = SP_QRL
        cw_sp[1] = ("Exch", f"TU {rst}{{EXCH}}")  # they know our call already
        cw_sp[2] = ("TU", "TU {LOG}")
        phone = [("CQ", ""), ("Exch", ""), ("TU", ""), ("QRZ", ""), *[("", "")] * 8]
        banks = {"CW.RUN": cw_run, "CW.SP": cw_sp, "PHONE.RUN": phone, "PHONE.SP": list(phone)}
        for bank, keys in (self.spec.get("macros") or {}).items():
            if bank not in banks:
                raise ValueError(f"{self.id}: unknown macro bank {bank}")
            for key, (label, content) in keys.items():
                banks[bank][int(key) - 1] = (label, content)
        return {
            bank: [Macro(i + 1, label, content) for i, (label, content) in enumerate(specs)]
            for bank, specs in banks.items()
        }

    # --- exchange ---
    def exchange_fields(self) -> list[ExchangeField]:
        out: list[ExchangeField] = []
        for f in self.spec.get("exchange", []):
            pattern = f.get("pattern")
            validator = None
            if pattern:
                rx = re.compile(pattern, re.IGNORECASE)
                validator = _fullmatch(rx)
            out.append(
                ExchangeField(
                    name=f["name"],
                    label=f.get("label", f["name"].title()),
                    required=bool(f.get("required", True)),
                    validator=validator,
                    sent=bool(f.get("sent", False)),
                )
            )
        return out

    # --- validity & dupes ---
    def allowed_bands(self) -> set[str]:
        return set(self.spec.get("bands") or _ALL_BANDS)

    def dupe_key(self, qso: QSO) -> tuple:
        rule = self.spec.get("dupe", "band")
        call = qso.call.upper()
        if rule == "none":
            return ("uuid", qso.uuid)
        if rule == "once":
            key: tuple = (call,)
        elif rule == "band_mode":
            key = (call, qso.band_label, qso.mode_group.value)
        else:
            key = (call, qso.band_label)
        hours = self.spec.get("dupe_period_hours")
        if hours:
            key += (int(qso.timestamp.timestamp() // (float(hours) * 3600)),)
        return key

    # --- scoring ---
    def _ctx(self, qso: QSO) -> _Ctx:
        return _Ctx(qso, self._me, self._config.sent_exchange, self._config.my_call)

    def qso_points(self, qso: QSO) -> int:
        return _points(self.spec.get("points"), self._ctx(qso))

    def multipliers(self, qso: QSO) -> set[tuple[str, str]]:
        rules = self.spec.get("mults") or []
        if not rules:
            return set()
        ctx = self._ctx(qso)
        out: set[tuple[str, str]] = set()
        for rule in rules:
            if not _check(rule.get("when"), ctx):
                continue
            kind = rule.get("kind", "field")
            if kind == "field":
                mtype = rule["field"]
                value = _transform(ctx.field(mtype), rule.get("transform"))
            elif kind == "dxcc":
                mtype, value = "dxcc", ctx.them.entity.upper() if ctx.them else ""
            elif kind == "wpx_prefix":
                mtype, value = "wpx", cty.wpx_prefix(qso.call)
            elif kind == "continent":
                mtype, value = "continent", ctx.them.continent if ctx.them else ""
            elif kind == "cq_zone":
                mtype, value = "cq_zone", str(ctx.them.cq_zone) if ctx.them else ""
            elif kind == "itu_zone":
                mtype, value = "itu_zone", str(ctx.them.itu_zone) if ctx.them else ""
            elif kind == "call":
                mtype, value = "call", qso.call.upper()
            elif kind == "call_last":
                mtype, value = "call_last", qso.call.strip().upper()[-1:]
            elif kind == "slot":
                # A constant — so with ``per`` it counts bands / modes / band-modes used.
                mtype, value = "slot", "*"
            else:
                raise ValueError(f"unknown catalog mult kind: {kind}")
            if not value:
                continue
            per = rule.get("per", "contest")
            if per == "band":
                value = f"{value}@{qso.band_label}"
            elif per == "mode":
                value = f"{value}@{qso.mode_group.value}"
            elif per == "band_mode":
                value = f"{value}@{qso.band_label}/{qso.mode_group.value}"
            out.add((mtype, value))
        return out

    @property
    def mult_label(self) -> str:  # type: ignore[override]
        labels = [r.get("label") for r in self.spec.get("mults") or [] if r.get("label")]
        return " + ".join(dict.fromkeys(labels)) or "Mults"

    def score(self, qsos: Iterable[QSO], config: ContestConfig) -> ScoreSummary:
        self.bind(config)
        base = super().score(qsos, config)
        formula = self.spec.get("score", "points_x_mults")
        if formula == "points":
            base.total = base.qso_points
        elif formula == "qso_count":
            base.total = base.qso_count
        elif formula == "points_x_one_plus_mults":
            base.total = base.qso_points * (1 + base.mult_count)
        return base

    def sent_exchange_tokens(self, config: ContestConfig, serial: int | None) -> list[str]:
        """Our sent exchange (after RST): fixed fields in order, with the serial
        number where the contest sends one (or in a "value or #" field we left
        blank, e.g. a DX station in a "Prov or #" contest)."""
        out: list[str] = []
        serial_used = False
        for f in self.spec.get("exchange", []):
            if f.get("sent"):
                value = str(config.sent_exchange.get(f["name"], "")).upper()
                if not value and self.sends_serial and serial is not None:
                    value, serial_used = str(serial), True
                if value:
                    out.append(value)
            elif f["name"] == "serial" and serial is not None:
                out.append(str(serial))
                serial_used = True
        if self.sends_serial and not serial_used and serial is not None:
            out.insert(0, str(serial))
        return out

    # --- export ---
    def cabrillo_qso_line(self, qso: QSO, config: ContestConfig) -> str:
        freq_khz = qso.freq_hz // 1000
        mode = _CABRILLO_MODE[qso.mode_group]
        date = qso.timestamp.strftime("%Y-%m-%d")
        time = qso.timestamp.strftime("%H%M")
        rst = bool(self.spec.get("rst", True))
        sent: list[str] = []
        rcvd: list[str] = []
        if rst:
            sent.append(qso.rst_sent or "599")
            rcvd.append(qso.rst_rcvd or "599")
        serial_used = False
        for f in self.spec.get("exchange", []):
            name = f["name"]
            if f.get("sent"):
                value = str(config.sent_exchange.get(name, "")).upper()
                if not value and self.sends_serial and qso.serial_sent is not None:
                    value, serial_used = str(qso.serial_sent), True
                sent.append(value or "-")
            elif name == "serial" and qso.serial_sent is not None:
                sent.append(str(qso.serial_sent))
                serial_used = True
            rcvd.append(qso.exchange_rcvd.get(name, "") or "-")
        if self.sends_serial and not serial_used and qso.serial_sent is not None:
            sent.insert(1 if rst else 0, str(qso.serial_sent))
        return (
            f"QSO: {freq_khz:>5} {mode} {date} {time} {config.my_call.upper():<13} "
            f"{' '.join(f'{v:<4}' for v in sent)} {qso.call.upper():<13} "
            f"{' '.join(f'{v:<4}' for v in rcvd)}"
        ).rstrip()


def _fullmatch(rx: re.Pattern[str]):
    return lambda value: rx.fullmatch(value) is not None


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=1)
def load_catalog(path: Path = CATALOG_PATH) -> list[dict[str, Any]]:
    """The catalog entries (list of dicts), sorted by name."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return sorted(data["contests"], key=lambda e: e["name"].lower())


def catalog_ids() -> list[str]:
    """Ids of every catalog contest, in display order."""
    return [e["id"] for e in load_catalog()]


def _register_all() -> None:
    for entry in load_catalog():
        cls_name = "Catalog_" + re.sub(r"\W", "_", entry["id"])
        cls = type(
            cls_name,
            (CatalogContest,),
            {
                "id": entry["id"],
                "name": entry["name"],
                "cabrillo_name": entry.get("cabrillo", ""),
                "exchanges_rst": bool(entry.get("rst", True)),
                "spec": entry,
            },
        )
        register(cls)


_register_all()
