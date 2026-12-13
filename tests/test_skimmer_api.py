"""Skimmer worked-before API: request parsing, the band+mode rule, and TCP serving."""

from __future__ import annotations

import asyncio

from partyhams.app.session import build_session
from partyhams.app.skimmer_api import (
    SkimmerApiServer,
    handle_line,
    log_revision,
    parse_band,
    parse_mode,
)
from partyhams.app.state import AppState, load_state, save_state
from partyhams.core.models import Mode

FD = {"class": "2A", "section": "EPA"}


def make_session():
    return build_session(
        contest_id="arrl-field-day",
        my_call="W7ABC",
        sent_exchange={"class": "1E", "section": "OR"},
        network=None,
        hunters_db=None,
    )


def test_parse_band_accepts_hz_khz_mhz_and_labels():
    assert parse_band("14025300").label == "20m"
    assert parse_band("14025.3").label == "20m"
    assert parse_band("14.0253").label == "20m"
    assert parse_band("7030").label == "40m"
    assert parse_band("1830").label == "160m"
    assert parse_band("20m").label == "20m"
    assert parse_band("20M").label == "20m"
    assert parse_band("70cm").label == "70cm"
    assert parse_band("11000000") is None  # out of band
    assert parse_band("abc") is None
    assert parse_band("-5") is None


def test_parse_mode():
    assert parse_mode(None) is Mode.CW
    assert parse_mode("cw") is Mode.CW
    assert parse_mode("SSB") is Mode.USB
    assert parse_mode("FT8") is Mode.FT8
    assert parse_mode("BOGUS") is None


def test_check_is_per_band_and_mode_group():
    s = make_session()
    s.record_qso(call="K1ABC", freq_hz=14_030_000, mode=Mode.CW, exchange=FD)
    assert handle_line("CHECK K1ABC 14025000 CW", s) == "WORKED K1ABC 20m CW"
    assert handle_line("check k1abc 14025.0", s) == "WORKED K1ABC 20m CW"  # mode defaults CW
    assert handle_line("CHECK K1ABC 7025000 CW", s) == "NEW K1ABC 40m CW"  # other band
    assert handle_line("CHECK K1ABC 14250000 USB", s) == "NEW K1ABC 20m USB"  # other mode
    assert handle_line("CHECK W1AW 14025000 CW", s) == "NEW W1AW 20m CW"  # other call
    s.record_qso(call="N0AW", freq_hz=14_250_000, mode=Mode.LSB, exchange=FD)
    assert handle_line("CHECK N0AW 20m USB", s) == "WORKED N0AW 20m USB"  # same phone group


def test_deleted_qso_is_new_again():
    s = make_session()
    qso = s.record_qso(call="K1ABC", freq_hz=14_030_000, mode=Mode.CW, exchange=FD)
    assert handle_line("CHECK K1ABC 20m", s).startswith("WORKED")
    s.delete_qso(qso)
    assert handle_line("CHECK K1ABC 20m", s).startswith("NEW")


def test_errors_and_misc_commands():
    s = make_session()
    assert handle_line("PING", s) == "PONG"
    assert handle_line("HELLO", s) == "PARTYHAMS 1 arrl-field-day W7ABC"
    assert handle_line("CHECK K1ABC", s).startswith("ERR usage")
    assert handle_line("CHECK K1ABC 11000000", s).startswith("ERR unknown band")
    assert handle_line("CHECK K1ABC 20m XYZ", s).startswith("ERR unknown mode")
    assert handle_line("FROB", s).startswith("ERR unknown command")
    assert handle_line("CHECK K1ABC 20m", None) == "ERR no log open"


def test_revision_changes_when_the_log_changes():
    s = make_session()
    before = handle_line("REV", s)
    assert handle_line("REV", s) == before  # stable while nothing changes
    qso = s.record_qso(call="K1ABC", freq_hz=14_030_000, mode=Mode.CW, exchange=FD)
    after_add = log_revision(s)
    assert f"REV {after_add}" != before
    s.delete_qso(qso)
    assert log_revision(s) != after_add
    assert log_revision(make_session()) != log_revision(s)  # another log


async def test_server_answers_over_tcp():
    s = make_session()
    s.record_qso(call="K1ABC", freq_hz=14_030_000, mode=Mode.CW, exchange=FD)
    current = {"session": s}
    server = SkimmerApiServer(lambda: current["session"])
    assert await server.start("127.0.0.1", 0)
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
        writer.write(b"CHECK K1ABC 14025000 CW\nCHECK W1AW 14025000 CW\n\nPING\n")
        await writer.drain()
        replies = [(await reader.readline()).decode().strip() for _ in range(3)]
        assert replies == ["WORKED K1ABC 20m CW", "NEW W1AW 20m CW", "PONG"]
        assert server.client_count == 1

        # The answer follows whichever log is open now.
        current["session"] = make_session()
        writer.write(b"CHECK K1ABC 20m\n")
        await writer.drain()
        assert (await reader.readline()).decode().strip() == "NEW K1ABC 20m CW"
        writer.close()
    finally:
        await server.stop()
    assert not server.running


async def test_server_reports_a_port_in_use():
    first = SkimmerApiServer(lambda: None)
    second = SkimmerApiServer(lambda: None)
    assert await first.start("127.0.0.1", 0)
    try:
        assert not await second.start("127.0.0.1", first.port)
        assert "can't listen" in second.last_error
        assert not second.running
    finally:
        await first.stop()


def test_settings_round_trip(tmp_path):
    path = tmp_path / "state.json"
    assert AppState().skimmer_api_enabled is False
    save_state(
        AppState(skimmer_api_enabled=True, skimmer_api_port=6000, skimmer_api_lan=True), path
    )
    loaded = load_state(path)
    assert (loaded.skimmer_api_enabled, loaded.skimmer_api_port, loaded.skimmer_api_lan) == (
        True,
        6000,
        True,
    )


def test_dialog_returns_settings():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.skimmer_api_dialog import SkimmerApiDialog

    _app = QApplication.instance() or QApplication([])
    dialog = SkimmerApiDialog(True, 6000, False, status="Not running.")
    assert dialog.settings() == (True, 6000, False)
    dialog._enabled.setChecked(False)
    assert not dialog._port.isEnabled()
    assert dialog.settings()[0] is False
