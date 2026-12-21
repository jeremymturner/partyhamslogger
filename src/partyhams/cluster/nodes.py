"""The bundled library of public DX cluster nodes.

Every node answered with a login prompt when last checked (December 2026). Places and
software come from the nodes' own welcome text where they give it. Nodes come and go,
so the user can add their own ``host:port`` too, and :mod:`~partyhams.cluster.directory`
adds a couple of hundred more with live details.
"""

from __future__ import annotations

from dataclasses import dataclass

CC, SPIDER, AR, RBN = "CC Cluster", "DXSpider", "AR-Cluster", "Skimmer feed"


@dataclass(frozen=True)
class ClusterNode:
    name: str
    host: str
    port: int
    place: str = ""
    software: str = ""
    #: Commands that turn relayed skimmer spots on and off, where the node documents
    #: them. Those nodes send only people's spots until asked.
    skimmer_on: str = ""
    skimmer_off: str = ""
    #: The node's call in hamcluster.net's list, for its uptime and users.
    listed_as: str = ""

    @property
    def endpoint(self) -> str:
        return f"{self.host}:{self.port}"


def _cc(name: str, host: str, port: int, place: str, listed_as: str = "") -> ClusterNode:
    return ClusterNode(
        name, host, port, place, CC, "set/skimmer", "set/noskimmer", listed_as=listed_as
    )


NODES: tuple[ClusterNode, ...] = (
    _cc("VE7CC", "dxc.ve7cc.net", 23, "BC, Canada", "VE7CC-1"),
    ClusterNode(
        "W3LPL",
        "w3lpl.net",
        7373,
        "MD, USA",
        SPIDER,
        "set/skimmer",
        "unset/skimmer",
        listed_as="W3LPL-1",
    ),
    ClusterNode("NC7J", "dxc.nc7j.com", 7373, "USA", AR, listed_as="NC7J-1"),
    ClusterNode("K1TTT", "k1ttt.net", 7373, "MA, USA", AR, listed_as="K1TTT"),
    ClusterNode("WC2L", "dxc.wc2l.com", 7373, "USA", AR),
    ClusterNode("W1NR (YCCC)", "dxc.w1nr.net", 7300, "MA, USA", SPIDER, listed_as="W1NR"),
    ClusterNode("W1DX", "dxusa.net", 7300, "CT, USA", SPIDER, listed_as="W1DX"),
    _cc("AE5E", "dxc.ae5e.com", 7300, "MN, USA", "AE5E"),
    _cc("K0XM", "dxc.k0xm.net", 7300, "MO, USA"),
    _cc("AI9T", "dxc.ai9t.com", 7300, "IL, USA", "AI9T"),
    _cc("W8WTS", "dxc.w8wts.net", 7373, "USA", "W8WTS-3"),
    _cc("N4ZKF", "dxc.n4zkf.com", 7373, "FL, USA", "N4ZKF-1"),
    ClusterNode("WA9PIE", "dxc.wa9pie.net", 8000, "USA", SPIDER, listed_as="WA9PIE-2"),
    ClusterNode("G3LRS", "dxc.g3lrs.org.uk", 7300, "Leicester, UK", SPIDER, listed_as="G3LRS-2"),
    ClusterNode("GB7DJK", "gb7djk.dxcluster.net", 7300, "UK", SPIDER, listed_as="GB7DJK"),
    ClusterNode("GB7MBC", "gb7mbc.net", 8000, "UK", SPIDER, listed_as="GB7MBC"),
    ClusterNode("PI4CC", "dxc.pi4cc.nl", 8000, "Netherlands", SPIDER, listed_as="PI4CC"),
    ClusterNode("HamQTH", "hamqth.com", 7300, "Czechia", SPIDER, listed_as="OK2CQR-1"),
    # Raw skimmer firehoses: every spot worldwide, and they ignore commands.
    ClusterNode("RBN CW/RTTY", "telnet.reversebeacon.net", 7000, "Worldwide", RBN),
    ClusterNode("RBN FT8", "telnet.reversebeacon.net", 7001, "Worldwide", RBN),
)


def node_for(endpoint: str, place: str = "") -> ClusterNode:
    """A bare entry for a ``host:port`` that no list describes."""
    host, _sep, port = endpoint.partition(":")
    return ClusterNode(host, host, int(port or 23), place)
