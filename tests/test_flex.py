"""FlexRadio client against a fake SmartSDR server, plus loopback discovery."""

from __future__ import annotations

import asyncio
import socket

from fake_flex import FakeFlex, build_discovery_packet

from partyhams.core.models import Mode
from partyhams.radio.flex import FlexRadio, discover


async def test_connect_handshake_and_read_state():
    fake = FakeFlex()
    host, port = await fake.start()
    radio = FlexRadio(host, port)
    await radio.connect()

    assert radio.version == "1.4.0.0"
    assert radio.handle == "1A2B3C4D"

    state = await radio.read_state()
    assert state.freq_hz == 14_074_000
    assert state.mode is Mode.USB

    band = radio.current_band()
    assert band is not None and band.label == "20m"

    info = radio.radio_info()
    assert info.model == "FLEX-6500"
    assert info.callsign == "W7ABC"

    slices = radio.slices()
    assert slices[0]["index"] == 0
    assert slices[0]["band"] == "20m"
    assert slices[0]["active"] is True

    assert "20" in radio.bands()  # band info captured from sub radio all

    await radio.disconnect()
    await fake.stop()


async def test_set_frequency_and_mode():
    fake = FakeFlex()
    host, port = await fake.start()
    radio = FlexRadio(host, port)
    await radio.connect()

    await radio.set_frequency(7_030_000)
    assert fake.slices[0]["RF_frequency"] == "7.030000"
    # The radio doesn't echo our own change back; we record it when it's acked.
    assert (await radio.read_state()).freq_hz == 7_030_000

    await radio.set_mode(Mode.LSB)
    assert fake.slices[0]["mode"] == "LSB"
    assert (await radio.read_state()).mode is Mode.LSB

    await radio.disconnect()
    await fake.stop()


async def test_send_cw_via_cwx():
    fake = FakeFlex()
    host, port = await fake.start()
    radio = FlexRadio(host, port)
    await radio.connect()

    await radio.send_cw("CQ FD W7ABC", wpm=26)
    assert fake.cw_wpm == "26"
    # Spaces round-trip through the 0x7F encoding.
    assert fake.cwx_sent == ["CQ FD W7ABC"]

    await radio.disconnect()
    await fake.stop()


async def test_stop_tx_clears_cwx():
    fake = FakeFlex()
    host, port = await fake.start()
    radio = FlexRadio(host, port)
    await radio.connect()

    await radio.send_cw("CQ TEST W7ABC")
    await radio.stop_tx()
    assert fake.cwx_cleared is True

    await radio.disconnect()
    await fake.stop()


async def test_discover_loopback():
    # Find a free UDP port, then run discovery on it and unicast a packet to it.
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    task = asyncio.create_task(discover(timeout=0.4, port=port))
    await asyncio.sleep(0.05)  # let the listener bind
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sender.sendto(
        build_discovery_packet({"model": "FLEX-6500", "serial": "S1", "ip": "192.168.1.77"}),
        ("127.0.0.1", port),
    )
    sender.close()

    radios = await task
    assert any(r.model == "FLEX-6500" and r.ip == "192.168.1.77" for r in radios)


async def test_rit_steps_and_clears_on_active_slice():
    from partyhams.radio.base import Capability

    fake = FakeFlex()
    host, port = await fake.start()
    radio = FlexRadio(host, port)
    await radio.connect()
    assert radio.supports(Capability.RIT_XIT)

    assert await radio.adjust_rit(10) == 10
    assert await radio.adjust_rit(-30) == -20
    assert fake.slices[0]["rit_on"] == "1"
    assert fake.slices[0]["rit_freq"] == "-20"

    await radio.clear_rit()
    assert fake.slices[0]["rit_freq"] == "0"
    assert radio.rit_hz == 0

    await radio.disconnect()
    await fake.stop()


async def test_rit_follows_slice_status():
    fake = FakeFlex()
    fake.slices[0]["rit_freq"] = "150"  # set on the radio before we connect
    host, port = await fake.start()
    radio = FlexRadio(host, port)
    await radio.connect()
    await radio.read_state()
    assert radio.rit_hz == 150
    assert await radio.adjust_rit(10) == 160

    await radio.disconnect()
    await fake.stop()


async def test_rit_keeps_stepping_across_polls_without_a_status_echo():
    # Regression: the real radio never sends our own RIT change back to us, so a poll
    # between key presses used to resync the stale connect-time value (0) and the
    # next press restarted from +10 Hz.
    fake = FakeFlex()
    host, port = await fake.start()
    radio = FlexRadio(host, port)
    await radio.connect()

    for expected in (10, 20, 30, 40):
        assert await radio.adjust_rit(10) == expected
        await radio.read_state()  # the poller runs between presses
    assert radio.rit_hz == 40
    assert fake.slices[0]["rit_freq"] == "40"

    await radio.disconnect()
    await fake.stop()


async def test_other_clients_change_still_reaches_us():
    # A change made by another client (SmartSDR, the radio's knob) does arrive.
    fake = FakeFlex()
    host, port = await fake.start()
    radio = FlexRadio(host, port)
    await radio.connect()
    other = FlexRadio(host, port)
    await other.connect()

    await other.adjust_rit(120)
    for _ in range(20):
        await radio.read_state()
        if radio.rit_hz == 120:
            break
        await asyncio.sleep(0.01)
    assert radio.rit_hz == 120

    await other.disconnect()
    await radio.disconnect()
    await fake.stop()
