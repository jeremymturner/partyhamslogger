"""Saved settings for the DX Cluster & Bandmap window (Qt-free).

Persisted as the ``cluster`` object in ``state.json``. :meth:`ClusterSettings.from_dict`
tolerates a hand-edited or older file: anything unusable falls back to its default.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields

from partyhams.app.state import PORT_MAX, PORT_MIN, is_valid_host
from partyhams.cluster.nodes import NODES
from partyhams.cluster.spot_filter import CONTINENTS, SOURCES, SpotFilter, country_of

#: Mode filter choices: value -> label.
MODE_FILTERS = {
    "radio": "Same mode as radio",
    "all": "All modes",
    "CW": "CW",
    "PHONE": "Phone",
    "DIGITAL": "Digital",
}
SPOT_MINUTES_MIN, SPOT_MINUTES_MAX = 1, 240
TOLERANCE_MIN_HZ, TOLERANCE_MAX_HZ = 50, 5000
SKIMMERS_MAX = 9


def parse_endpoint(text: str) -> tuple[str, int] | None:
    """``"host:port"`` (or ``"host port"``, or just ``"host"`` for port 23)."""
    parts = text.strip().replace(":", " ").split()
    if not parts or len(parts) > 2 or not is_valid_host(parts[0]):
        return None
    port_text = parts[1] if len(parts) == 2 else "23"
    if not port_text.isdigit() or not PORT_MIN <= int(port_text) <= PORT_MAX:
        return None
    return parts[0], int(port_text)


def format_endpoint(host: str, port: int) -> str:
    return f"{host}:{port}"


@dataclass
class ClusterSettings:
    #: The node to connect to, as ``host:port``.
    endpoint: str = NODES[0].endpoint
    #: Nodes the user added, as ``host:port``.
    custom: list[str] = field(default_factory=list)
    #: Starred nodes, listed first.
    favorites: list[str] = field(default_factory=list)
    #: Spots per minute each node was sending when last used.
    node_rates: dict[str, int] = field(default_factory=dict)
    #: Show only clusters on this continent ("" = anywhere).
    node_region: str = ""
    #: Ask nodes that hold back skimmer spots to send them.
    ask_skimmer: bool = False
    #: Callsign to log in with; blank = the log's station call.
    login: str = ""
    #: Commands sent after login (filters and so on), one per line.
    commands: str = ""
    #: Connect as soon as the window opens.
    autoconnect: bool = False
    #: Whether the window was open, so it comes back on the next launch.
    window_open: bool = False
    #: Drop a spot this long after it was last heard.
    spot_minutes: int = 20
    #: How close the dial must be to a spot for its call to show as the hint.
    tolerance_hz: int = 300
    mode_filter: str = "radio"
    show_worked: bool = True
    #: Include POTA's own spot list, remembered separately for POTA logs and the rest.
    pota_in_pota_logs: bool = True
    pota_in_other_logs: bool = False
    # --- spot filters (see cluster/spot_filter.py) ---
    #: Master switch for everything below.
    filters_on: bool = True
    source: str = "all"
    spotter_continents: list[str] = field(default_factory=list)
    min_skimmers: int = 1
    dx_continents: list[str] = field(default_factory=list)
    hide_own_country: bool = False
    hide_beacons: bool = True
    mults_only: bool = False
    pota_only: bool = False
    pota_locations: list[str] = field(default_factory=list)
    #: Leave bands the contest doesn't use out of the Spots list.
    contest_bands_only: bool = True
    blocked_calls: list[str] = field(default_factory=list)
    blocked_spotters: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict) -> ClusterSettings:
        out = cls()
        for f in fields(cls):
            value = data.get(f.name)
            if type(value) is type(getattr(out, f.name)):
                setattr(out, f.name, value)
        out.custom = [c for c in out.custom if isinstance(c, str) and parse_endpoint(c)]
        if parse_endpoint(out.endpoint) is None:
            out.endpoint = cls().endpoint
        out.spot_minutes = max(SPOT_MINUTES_MIN, min(SPOT_MINUTES_MAX, out.spot_minutes))
        out.tolerance_hz = max(TOLERANCE_MIN_HZ, min(TOLERANCE_MAX_HZ, out.tolerance_hz))
        if out.mode_filter not in MODE_FILTERS:
            out.mode_filter = "radio"
        if out.source not in SOURCES:
            out.source = "all"
        if out.node_region not in CONTINENTS:
            out.node_region = ""
        out.min_skimmers = max(1, min(SKIMMERS_MAX, out.min_skimmers))
        for name in ("spotter_continents", "dx_continents"):
            setattr(out, name, [c for c in getattr(out, name) if c in CONTINENTS])
        for name in ("favorites", "blocked_calls", "blocked_spotters", "pota_locations"):
            setattr(out, name, [v for v in getattr(out, name) if isinstance(v, str)])
        out.node_rates = {k: v for k, v in out.node_rates.items() if type(v) is int}
        return out

    def spot_filter(self, my_call: str, pota_on: bool = True) -> SpotFilter:
        """The filter these settings describe, for a station with call ``my_call``.
        Without POTA spots, "only POTA activators" would hide everything, so it's
        ignored."""
        my_call = my_call.strip().upper()
        if not self.filters_on:
            return SpotFilter(my_call=my_call)
        return SpotFilter(
            source=self.source,
            spotter_continents=frozenset(self.spotter_continents),
            min_skimmers=self.min_skimmers,
            dx_continents=frozenset(self.dx_continents),
            hide_country=country_of(my_call) if self.hide_own_country else "",
            hide_beacons=self.hide_beacons,
            pota_only=self.pota_only and pota_on,
            pota_locations=frozenset(self.pota_locations),
            blocked_calls=frozenset(self.blocked_calls),
            blocked_spotters=frozenset(self.blocked_spotters),
            my_call=my_call,
        )

    def to_dict(self) -> dict:
        return asdict(self)
