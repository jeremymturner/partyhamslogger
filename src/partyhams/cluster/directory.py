"""Live details of the world's cluster nodes, from hamcluster.net (Qt-free).

IW1QLH's Hamradio Cluster watches over 200 nodes and publishes how reliably each has
been up this month and how many users it has. We fetch that list at most once a day and
keep a copy, so the cluster table still has it offline. ``fetch`` is injectable, so
tests never touch the network.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.request import Request, urlopen

from partyhams.cluster.nodes import AR, CC, SPIDER, ClusterNode
from partyhams.cluster.spot_filter import base_call, country_of

URL = "http://www.hamcluster.net/api/GetUpNodes"
CREDIT = "hamcluster.net"
MAX_AGE_S = 24 * 3600.0
_TIMEOUT_S = 20
_MAX_BYTES = 1_000_000
_MAX_NODES = 2_000
_SOFTWARE = {"ccc": CC, "dxspider": SPIDER, "arc": AR, "clx": "CLX"}
_CALL_RE = re.compile(r"[A-Z0-9]{3,12}(-\d{1,2})?")
_HOST_RE = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")


@dataclass(frozen=True)
class NodeStats:
    call: str
    host: str
    port: int
    software: str
    uptime: int  # percent of this month
    up_days: int | None
    #: None if unknown, or not comparable: AR-Cluster nodes report thousands, which
    #: looks like their whole network's users rather than their own.
    users: int | None

    def as_node(self) -> ClusterNode:
        place = country_of(base_call(self.call)) or "Unknown"
        commands = ("set/skimmer", "set/noskimmer") if self.software == CC else ("", "")
        return ClusterNode(
            self.call, self.host, self.port, place, self.software, *commands, listed_as=self.call
        )


def parse_nodes(text: str) -> dict[str, NodeStats]:
    """The published list by node call. Entries that don't make sense are skipped;
    raises ValueError if it isn't the list at all."""
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("not a list of nodes")
    out: dict[str, NodeStats] = {}
    for row in data[:_MAX_NODES]:
        if not isinstance(row, dict):
            continue
        call = str(row.get("call") or "").strip().upper()
        host, _sep, port_text = str(row.get("ip") or "").strip().partition(":")
        port_text = port_text or "23"  # nodes listed without a port use telnet's own
        uptime = row.get("month_uptime_rate")
        if not (_CALL_RE.fullmatch(call) and _HOST_RE.fullmatch(host) and ".." not in host):
            continue
        if not (port_text.isascii() and port_text.isdigit() and 0 < int(port_text) < 65536):
            continue
        if type(uptime) is not int or not 0 <= uptime <= 100:
            continue
        software = _SOFTWARE.get(str(row.get("node_type", "")).lower(), "")
        users, days = row.get("locals"), row.get("updays")
        out[call] = NodeStats(
            call=call,
            host=host.lower(),
            port=int(port_text),
            software=software,
            uptime=uptime,
            up_days=days if type(days) is int and days >= 0 else None,
            users=users if type(users) is int and users >= 0 and software != AR else None,
        )
    if not out:
        raise ValueError("no usable nodes in the list")
    return out


def fetch_text(url: str = URL) -> str:
    request = Request(url, headers={"User-Agent": "partyhams-logger"})
    with urlopen(request, timeout=_TIMEOUT_S) as resp:  # noqa: S310 - fixed host
        data = resp.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("the node list is unexpectedly large")
    return data.decode("utf-8", errors="replace")


class NodeDirectory:
    """The latest node list, saved to ``path`` (None = memory only)."""

    def __init__(
        self, path: Path | None = None, fetch: Callable[[], str] = fetch_text
    ) -> None:
        self.path = path
        self.fetch = fetch
        self.stats: dict[str, NodeStats] = {}
        self.fetched_at = 0.0  # time.time(); 0 = never
        if path is not None:
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                self.stats = parse_nodes(json.dumps(saved["nodes"]))
                self.fetched_at = float(saved["fetched_at"])
            except (OSError, ValueError, KeyError, TypeError):
                pass  # none saved yet, or unreadable: fetch a new one

    def stale(self) -> bool:
        return not 0 <= time.time() - self.fetched_at < MAX_AGE_S

    def refresh(self) -> None:
        """Fetch and save the list. Blocking: run it in a thread. Raises OSError or
        ValueError on failure, keeping what we had."""
        text = self.fetch()
        self.stats = parse_nodes(text)
        self.fetched_at = time.time()
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"fetched_at": self.fetched_at, "nodes": json.loads(text)}
            self.path.write_text(json.dumps(payload), encoding="utf-8")
