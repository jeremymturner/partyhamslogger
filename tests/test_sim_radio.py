"""The simulated radio: CW timing, TX state, queueing, and front-panel controls."""

from __future__ import annotations

import asyncio

from partyhams.core.models import Mode
from partyhams.radio.base import Capability
from partyhams.radio.sim import SimRadio, cw_seconds, cw_units


def test_paris_is_fifty_units_with_word_gap():
    # The standard: "PARIS " is 50 units; without the trailing word gap, 43.
    assert cw_units("PARIS") == 43
    assert cw_units("PARIS PARIS") == 43 + 7 + 43
    assert cw_units("") == 0
    assert cw_units("~~~") == 0  # unknown characters are skipped


def test_cw_seconds_scales_with_speed():
    assert abs(cw_seconds("PARIS", 20) - 43 * 0.06) < 1e-9
    assert cw_seconds("CQ TEST", 40) < cw_seconds("CQ TEST", 20)


async def test_send_cw_holds_tx_then_drops():
    radio = SimRadio()
    radio.set_wpm_now(60)
    seen: list[bool] = []
    radio.listeners.append(lambda: seen.append(radio.transmitting))
    await radio.send_cw("E")  # one dit at 60 wpm = 20 ms
    assert radio.transmitting and radio.sending == "E"
    assert (await radio.read_state()).ptt
    await asyncio.sleep(0.1)
    assert not radio.transmitting and radio.sending == ""
    assert seen == [True, False]


async def test_sends_queue_back_to_back():
    radio = SimRadio()
    texts: list[str] = []
    radio.listeners.append(lambda: texts.append(radio.sending))
    await radio.send_cw("E", wpm=60)
    await radio.send_cw("T", wpm=60)
    await asyncio.sleep(0.2)
    assert texts == ["E", "T", ""]


async def test_stop_tx_aborts_sending_and_ptt():
    radio = SimRadio()
    await radio.send_cw("CQ TEST W1AW W1AW TEST", wpm=10)
    await radio.send_cw("MORE")
    radio.set_ptt_now(True)
    await radio.stop_tx()
    assert not radio.transmitting
    await asyncio.sleep(0.05)
    assert radio.sending == ""  # the queued text never started


async def test_panel_controls_reflect_in_state():
    radio = SimRadio()
    assert Capability.SEND_CW in radio.capabilities
    radio.tune(7_025_500)
    radio.set_mode_now(Mode.LSB)
    radio.set_wpm_now(500)  # clamped
    state = await radio.read_state()
    assert (state.freq_hz, state.mode, state.wpm) == (7_025_500, Mode.LSB, 60)
    await radio.set_frequency(14_250_000)
    await radio.set_mode(Mode.USB)
    assert (radio.freq_hz, radio.mode) == (14_250_000, Mode.USB)


# ---------------------------------------------------------------------- #
# UI: the panel and its hookup (offscreen Qt)
# ---------------------------------------------------------------------- #
def _qt():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_format_vfo():
    from partyhams.ui.sim_radio_window import format_vfo

    assert format_vfo(14_025_500) == "14.025.50"
    assert format_vfo(7_000_000) == "7.000.00"


def test_panel_shows_vfo_and_tx_and_drives_radio():
    _qt()
    from partyhams.ui.sim_radio_window import SimRadioWindow

    radio = SimRadio()
    win = SimRadioWindow(radio)
    assert win._vfo.text() == "14.025.00" and win._tx.text() == "RX"
    radio.set_ptt_now(True)
    assert win._tx.text() == "TX"
    radio.set_ptt_now(False)
    win.go_band("40m")  # CW: lands 25 kHz into the band
    assert radio.freq_hz == 7_025_000 and win._band_buttons["40m"].isChecked()
    win.tune_by(3)  # default step 100 Hz
    assert radio.freq_hz == 7_025_300
    win.go_band("20m")
    win.go_band("40m")  # remembers where we were
    assert radio.freq_hz == 7_025_300
    radio.set_mode_now(Mode.USB)
    win.go_band("80m")  # phone below 10 MHz -> LSB
    assert radio.mode is Mode.LSB and radio.freq_hz == 3_800_000
    win._goto.setText("21025.5")
    win._on_goto()
    assert radio.freq_hz == 21_025_500
    win.detach()
    assert not radio.listeners


def test_main_window_opens_panel_only_for_sim_radio():
    _qt()
    from partyhams.app.radio import RadioPoller
    from partyhams.app.session import build_session
    from partyhams.ui.main_window import MainWindow

    session = build_session(
        contest_id="arrl-field-day",
        my_call="W7ABC",
        sent_exchange={"class": "1E", "section": "OR"},
        network=None,
        db_path=":memory:",
    )
    w = MainWindow(session)
    w.set_poller(RadioPoller(SimRadio()))
    assert w._sim_window is not None and w._sim_action.isVisible()
    w.set_poller(None)
    assert w._sim_window is None and not w._sim_action.isVisible()


def test_factory_builds_sim_radio():
    _qt()
    from partyhams.ui.app import _poller_from_radio

    poller = _poller_from_radio({"kind": "sim", "conn": ""})
    assert isinstance(poller.radio, SimRadio)
