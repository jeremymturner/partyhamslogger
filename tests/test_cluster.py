"""Unit tests for DX-cluster spot parsing and the async client (fake server)."""

from __future__ import annotations

import asyncio

import pytest
from fake_cluster import FakeCluster

from partyhams.cluster import ClusterClient, parse_spot
from partyhams.cluster.nodes import NODES, node_for


def test_parse_basic_spot():
    spot = parse_spot("DX de W3LPL:     14025.0  DX0CALL      CW 599 NICE     1234Z")
    assert spot is not None
    assert spot.spotter == "W3LPL"
    assert spot.dx_call == "DX0CALL"
    assert spot.freq_hz == 14_025_000  # kHz -> Hz
    assert spot.band == "20m"
    assert spot.time == "1234Z"
    assert "CW 599 NICE" in spot.comment


def test_parse_varying_whitespace_and_no_colon():
    spot = parse_spot("DX de VE7CC 7040.5 K1ABC strong 1300Z")
    assert spot is not None
    assert spot.spotter == "VE7CC"
    assert spot.dx_call == "K1ABC"
    assert spot.freq_hz == 7_040_500
    assert spot.band == "40m"
    assert spot.comment == "strong"
    assert spot.time == "1300Z"


def test_parse_no_comment():
    spot = parse_spot("DX de K3LR:   21300.0  W7XYZ   1500Z")
    assert spot is not None
    assert spot.dx_call == "W7XYZ"
    assert spot.freq_hz == 21_300_000
    assert spot.band == "15m"
    assert spot.comment == ""


def test_parse_lowercase_calls_uppercased():
    spot = parse_spot("DX de oh2aq: 14250.5 jw7abc nice 0900Z")
    assert spot is not None
    assert spot.spotter == "OH2AQ"
    assert spot.dx_call == "JW7ABC"
    assert spot.freq_hz == 14_250_500


def test_parse_out_of_band_freq():
    spot = parse_spot("DX de N0XYZ:   99999.0  TEST  comment  0001Z")
    assert spot is not None
    assert spot.band == "?"


def test_parse_three_digit_time():
    spot = parse_spot("DX de N1AAA: 14010.0 G3ABC  030Z")
    assert spot is not None
    assert spot.time == "030Z"


def test_non_spot_lines_return_none():
    for line in [
        "",
        "Please enter your callsign:",
        "login: ",
        "W3LPL de N0CALL 14-Jun-2026 1234Z dxspider >",
        "WWV de VE7CC <12>:   SFI=120, A=5, K=2",
        "Hello and welcome to the cluster",
        "DX de noidea",  # malformed: no freq/call
    ]:
        assert parse_spot(line) is None


def test_bundled_nodes_well_formed():
    assert NODES
    assert len({n.name for n in NODES}) == len({n.endpoint for n in NODES}) == len(NODES)
    for node in NODES:
        assert node.name and node.place and "." in node.host
        assert 0 < node.port < 65536
        assert bool(node.skimmer_on) == bool(node.skimmer_off)
    assert (node_for("a.b:73").host, node_for("a.b:73").port) == ("a.b", 73)


async def test_client_logs_in_and_parses_spots():
    fake = FakeCluster()
    host, port = await fake.start()
    spots = []
    statuses = []
    client = ClusterClient(
        host, port, "N0CALL", on_spot=spots.append, on_status=statuses.append
    )
    await client.connect()
    await asyncio.wait_for(client.run(), timeout=2.0)
    await client.disconnect()
    await fake.stop()

    assert fake.login == "N0CALL"  # we answered the login prompt
    assert [s.dx_call for s in spots] == ["DX0CALL", "K1ABC"]
    assert spots[0].freq_hz == 14_025_000
    assert spots[1].band == "40m"
    assert any("Logged in" in s for s in statuses)


async def test_client_supports_async_on_spot():
    fake = FakeCluster(spots=["DX de W1AW: 14000.0 K2XX hi 1200Z"])
    host, port = await fake.start()
    spots = []

    async def on_spot(spot):
        await asyncio.sleep(0)
        spots.append(spot)

    client = ClusterClient(host, port, "N0CALL", on_spot=on_spot)
    await client.connect()
    await asyncio.wait_for(client.run(), timeout=2.0)
    await client.disconnect()
    await fake.stop()

    assert len(spots) == 1
    assert spots[0].dx_call == "K2XX"


def test_parse_skimmer_spots():
    spot = parse_spot("DX de KM3T-2-#:   7018.9  K1ABC   CW    24 dB  22 WPM  CQ      0203Z")
    assert (spot.spotter, spot.freq_hz, spot.dx_call) == ("KM3T-2-#", 7_018_900, "K1ABC")
    assert spot.comment == "CW    24 dB  22 WPM  CQ"
    assert spot.is_skimmer
    # Colon hard against the frequency, a grid after the time, and a terminal bell.
    spot = parse_spot("DX de W3LPL-#:14025.0  DL1AA/P  hi 1234Z FM19\x07\x07")
    assert (spot.freq_hz, spot.dx_call, spot.time) == (14_025_000, "DL1AA/P", "1234Z")


def test_strip_telnet_negotiation_split_across_reads():
    from partyhams.cluster import strip_telnet

    assert strip_telnet(b"\xff\xfb\x01hi\xff\xff") == (b"hi\xff", b"")
    text, tail = strip_telnet(b"log\xff\xfd")
    assert (text, tail) == (b"log", b"\xff\xfd")
    assert strip_telnet(tail + b"\x18in: ") == (b"in: ", b"")
    assert strip_telnet(b"a\xff\xfa\x18\x01\xff\xf0b") == (b"ab", b"")


async def _serve(handler):
    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    return server, *server.sockets[0].getsockname()[:2]


async def test_client_answers_a_prompt_with_no_newline_then_sends_commands(monkeypatch):
    import partyhams.cluster as cluster

    monkeypatch.setattr(cluster, "COMMAND_QUIET_S", 0.05)
    got = []

    async def handler(reader, writer):
        writer.write(b"Welcome. All calls are recorded.\r\n\xff\xfb\x01login: ")
        for _ in range(2):
            got.append((await reader.readline()).decode().strip())
        writer.write(b"DX de W1AW-#: 14000.0 K2XX CW 1200Z\r\n")
        await writer.drain()
        writer.close()

    server, host, port = await _serve(handler)
    spots = []
    client = ClusterClient(
        host, port, "N0CALL", on_spot=spots.append, commands=["set/skimmer", " "]
    )
    await asyncio.wait_for(client.run(), timeout=2.0)
    server.close()
    assert got == ["N0CALL", "set/skimmer"]
    assert [s.dx_call for s in spots] == ["K2XX"]


async def test_client_logs_in_even_without_a_recognised_prompt(monkeypatch):
    import partyhams.cluster as cluster

    monkeypatch.setattr(cluster, "LOGIN_FALLBACK_S", 0.05)
    got = []

    async def handler(reader, writer):
        writer.write(b"Hello\r\n")
        got.append((await reader.readline()).decode().strip())
        writer.close()

    server, host, port = await _serve(handler)
    await asyncio.wait_for(ClusterClient(host, port, "N0CALL").run(), timeout=2.0)
    server.close()
    assert got == ["N0CALL"]


async def test_run_forever_reconnects_until_disconnected(monkeypatch):
    import partyhams.cluster as cluster

    monkeypatch.setattr(cluster, "RECONNECT_MIN_S", 0.01)
    connections = []
    third = asyncio.Event()

    async def handler(reader, writer):
        connections.append(1)
        if len(connections) == 3:
            third.set()
            await reader.read()
        writer.close()

    server, host, port = await _serve(handler)
    client = ClusterClient(host, port, "N0CALL")
    task = asyncio.create_task(client.run_forever())
    await asyncio.wait_for(third.wait(), timeout=2.0)
    await client.disconnect()
    await asyncio.wait_for(task, timeout=2.0)
    server.close()
    assert len(connections) == 3


async def test_commands_wait_while_the_node_asks_a_question(monkeypatch):
    import partyhams.cluster as cluster

    monkeypatch.setattr(cluster, "COMMAND_QUIET_S", 0.03)
    got, early = [], []

    async def handler(reader, writer):
        writer.write(b"login: ")
        got.append((await reader.readline()).decode().strip())
        writer.write(b"password: ")
        try:
            early.append(await asyncio.wait_for(reader.readline(), 0.2))
        except TimeoutError:
            pass
        writer.write(b"\r\nW1AW de NODE 1234Z dxspider >\r\n")
        got.append((await reader.readline()).decode().strip())
        writer.close()

    server, host, port = await _serve(handler)
    statuses = []
    client = ClusterClient(
        host, port, "N0CALL", on_status=statuses.append, commands=["set/skimmer"]
    )
    await asyncio.wait_for(client.run(), timeout=2.0)
    server.close()
    assert early == []
    assert got == ["N0CALL", "set/skimmer"]
    assert any("asking a question" in s for s in statuses)


async def test_run_forever_gives_up_when_the_login_keeps_being_dropped(monkeypatch):
    import partyhams.cluster as cluster

    monkeypatch.setattr(cluster, "RECONNECT_MIN_S", 0.01)
    logins = []

    async def handler(reader, writer):
        writer.write(b"login: ")
        logins.append(await reader.readline())
        writer.close()

    server, host, port = await _serve(handler)
    client = ClusterClient(host, port, "W0CPH")
    with pytest.raises(cluster.LoginDropped, match="W0CPH"):
        await asyncio.wait_for(client.run_forever(), timeout=2.0)
    server.close()
    assert len(logins) == cluster.MAX_LOGIN_DROPS


async def test_a_reconnect_sends_the_current_commands(monkeypatch):
    import partyhams.cluster as cluster

    monkeypatch.setattr(cluster, "COMMAND_QUIET_S", 0.02)
    monkeypatch.setattr(cluster, "RECONNECT_MIN_S", 0.01)
    wanted, got = ["first"], []

    async def handler(reader, writer):
        writer.write(b"login: ")
        await reader.readline()
        got.append((await reader.readline()).decode().strip())
        wanted[:] = ["second"]
        writer.close()

    server, host, port = await _serve(handler)
    client = ClusterClient(host, port, "N0CALL", commands=lambda: wanted)
    task = asyncio.create_task(client.run_forever())
    for _ in range(200):
        await asyncio.sleep(0.01)
        if len(got) >= 2:
            break
    await client.disconnect()
    task.cancel()
    server.close()
    assert got[:2] == ["first", "second"]
