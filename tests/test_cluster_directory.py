"""The online list of cluster nodes: parsing untrusted data, saving, going stale."""

from __future__ import annotations

import json
import time

import pytest

from partyhams.cluster.directory import MAX_AGE_S, NodeDirectory, parse_nodes

ROWS = [
    {"call": "VE7CC-1", "ip": "ve7cc.net", "node_type": "CCC", "links": 66, "locals": 1022,
     "month_uptime_rate": 100, "updays": 44},
    {"call": "K3LR", "ip": "dx.k3lr.com:7373", "node_type": "arc", "locals": 7367,
     "month_uptime_rate": 99, "updays": 4},
    {"call": "9A0DXC", "ip": "9a0dxc.hamradio.hr:8000", "month_uptime_rate": 100},
]  # fmt: skip


def test_parse_nodes():
    nodes = parse_nodes(json.dumps(ROWS))
    ve7cc = nodes["VE7CC-1"]
    assert (ve7cc.host, ve7cc.port, ve7cc.uptime, ve7cc.users) == ("ve7cc.net", 23, 100, 1022)
    assert ve7cc.as_node().skimmer_on == "set/skimmer"
    assert nodes["K3LR"].users is None  # AR-Cluster counts aren't comparable
    assert nodes["K3LR"].as_node().place == "United States"
    assert (nodes["9A0DXC"].users, nodes["9A0DXC"].up_days) == (None, None)


@pytest.mark.parametrize(
    "bad",
    [
        {"ip": "a b.net"},
        {"ip": "a.net:0"},
        {"ip": "a.net:99999"},
        {"ip": "a..net:23"},
        {"ip": ""},
        {"ip": None},
        {"call": "<b>X</b>"},
        {"call": ""},
        {"call": None},
        {"month_uptime_rate": "100"},
        {"month_uptime_rate": 250},
        {"month_uptime_rate": None},
    ],
)
def test_nonsense_rows_are_skipped(bad):
    assert list(parse_nodes(json.dumps([{**ROWS[1], **bad}, ROWS[0], 7]))) == ["VE7CC-1"]


@pytest.mark.parametrize("text", ["", "<html>down</html>", "{}", "[]", "[1, 2]"])
def test_not_the_list_is_an_error(text):
    with pytest.raises(ValueError):
        parse_nodes(text)


def test_directory_saves_reloads_and_survives_failures(tmp_path):
    path = tmp_path / "x" / "nodes.json"
    directory = NodeDirectory(path, fetch=lambda: json.dumps(ROWS))
    assert directory.stale() and directory.stats == {}
    directory.refresh()
    assert not directory.stale()

    again = NodeDirectory(path, fetch=lambda: "<html>")
    assert set(again.stats) == {"VE7CC-1", "K3LR", "9A0DXC"} and not again.stale()
    again.fetched_at = time.time() - MAX_AGE_S - 1
    assert again.stale()
    with pytest.raises(ValueError):
        again.refresh()
    assert len(again.stats) == 3  # the old list is better than none

    path.write_text("junk")
    assert NodeDirectory(path).stats == {}
