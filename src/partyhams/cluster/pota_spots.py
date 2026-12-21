"""Who is activating a park right now, from POTA's own spot list (Qt-free).

``https://api.pota.app/spot/activator`` is the list behind the pota.app spots page. It
needs no login, and unlike a cluster it names the park, its location and the mode. Each
fetch is a complete snapshot: an activator who has left is simply no longer in it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.request import Request, urlopen

from partyhams.core.certs import ssl_context
from partyhams.core.models import Mode

URL = "https://api.pota.app/spot/activator"
_TIMEOUT_S = 15
_MAX_BYTES = 5_000_000
_MAX_SPOTS = 3_000
#: Trust POTA's own expiry within these limits, in seconds.
_EXPIRE_MIN_S, _EXPIRE_MAX_S = 60, 3600

_MODES = {
    "CW": Mode.CW, "USB": Mode.USB, "LSB": Mode.LSB, "FM": Mode.FM, "AM": Mode.AM,
    "RTTY": Mode.RTTY, "PSK31": Mode.PSK31, "FT8": Mode.FT8, "FT4": Mode.FT4,
}  # fmt: skip
_CALL_RE = re.compile(r"(?=.*\d)[A-Z0-9/]{3,15}")
_PARK_RE = re.compile(r"[A-Z0-9]{1,4}-\d{4,5}")
_QRT_RE = re.compile(r"\bQRT\b", re.IGNORECASE)


@dataclass(frozen=True)
class Park:
    ref: str  # e.g. "US-1234"
    name: str = ""
    #: Where it is, as POTA codes it: ("US-OH",), or several for one that spans states.
    locations: tuple[str, ...] = ()
    #: Other parks being activated at the same time.
    others: str = ""

    @property
    def state(self) -> str:
        """The US state or Canadian province, if it's in exactly one."""
        if len(self.locations) != 1:
            return ""
        country, _sep, state = self.locations[0].partition("-")
        return state if country in ("US", "CA") else ""


@dataclass(frozen=True)
class PotaSpot:
    spot_id: int
    call: str
    freq_hz: int
    mode: Mode | None  # None = work it out from mode_text and the frequency
    mode_text: str  # as given, e.g. "SSB"
    spotter: str
    comment: str
    is_skimmer: bool
    age_s: float
    expires_s: float  # seconds from now
    park: Park


def _text(value: object, limit: int = 200) -> str:
    return " ".join(str(value or "").split())[:limit]


def _parse_one(row: dict, now: datetime) -> PotaSpot | None:
    call, ref = _text(row.get("activator")).upper(), _text(row.get("reference")).upper()
    if row.get("invalid") or not _CALL_RE.fullmatch(call) or not _PARK_RE.fullmatch(ref):
        return None
    comment = _text(row.get("comments"))
    if _QRT_RE.search(comment):
        return None  # they've said they're finished
    freq_hz = round(float(row["frequency"]) * 1000)
    if not 0 < freq_hz < 10**12:
        return None
    spotted = datetime.fromisoformat(str(row["spotTime"]))
    if spotted.tzinfo is None:
        spotted = spotted.replace(tzinfo=UTC)
    mode_text = _text(row.get("mode"), 20).upper()
    spotter = _text(row.get("spotter"), 20).upper()
    expires = float(row.get("expire") or 0)
    locations = _text(row.get("locationDesc")).upper().replace(",", " ").split()
    return PotaSpot(
        spot_id=int(row["spotId"]),
        call=call,
        freq_hz=freq_hz,
        mode=_MODES.get(mode_text),
        mode_text=mode_text,
        spotter=spotter,
        comment=comment,
        is_skimmer=row.get("source") == "RBN" or spotter.endswith("#"),
        age_s=max(0.0, (now - spotted).total_seconds()),
        expires_s=max(_EXPIRE_MIN_S, min(_EXPIRE_MAX_S, expires)),
        park=Park(
            ref,
            _text(row.get("name") or row.get("parkName")),
            tuple(locations),
            _text(row.get("otherReferences")),
        ),
    )


def parse_pota_spots(text: str, now: datetime) -> list[PotaSpot]:
    """The published list. Entries that don't make sense are skipped; raises
    ValueError if it isn't the list at all."""
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("not a list of spots")
    out = []
    for row in data[:_MAX_SPOTS]:
        try:
            spot = _parse_one(row, now)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            continue
        if spot is not None:
            out.append(spot)
    return out


def fetch_text() -> str:
    request = Request(URL, headers={"User-Agent": "partyhams-logger"})
    with urlopen(request, timeout=_TIMEOUT_S, context=ssl_context()) as resp:  # noqa: S310
        data = resp.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("the spot list is unexpectedly large")
    return data.decode("utf-8", errors="replace")
