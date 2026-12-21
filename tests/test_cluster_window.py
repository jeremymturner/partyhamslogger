"""The cluster window with the real logging window, a simulated radio and fake spots."""

from __future__ import annotations

import asyncio
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from partyhams.app.cluster_settings import ClusterSettings  # noqa: E402
from partyhams.app.radio import RadioPoller  # noqa: E402
from partyhams.app.session import build_session  # noqa: E402
from partyhams.cluster import parse_spot  # noqa: E402
from partyhams.cluster.bandmap import Bandmap  # noqa: E402
from partyhams.cluster.directory import NodeDirectory  # noqa: E402
from partyhams.cluster.nodes import node_for  # noqa: E402
from partyhams.core.models import Mode  # noqa: E402
from partyhams.radio.sim import SimRadio  # noqa: E402


def _window():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.main_window import MainWindow

    QApplication.instance() or QApplication([])
    session = build_session(
        contest_id="cq-ww-cw",
        my_call="W7ABC",
        sent_exchange={"zone": "3"},
        network=None,
        db_path=":memory:",
    )
    return MainWindow(session)


@pytest.fixture
async def rig():
    """A logging window on 14.010 CW with the cluster window open and three spots."""
    w = _window()
    radio = SimRadio(freq_hz=14_010_000)
    poller = RadioPoller(radio, interval=0.01)
    await poller.start()
    w.set_poller(poller)
    w.set_cluster(ClusterSettings(window_open=True), Bandmap(), connect=False)
    _spots(w, ("K1ABC", 14020), ("DL1AA", 14025), ("K2XYZ", 14030), ("K9FT", 14074, "FT8"))
    await _settle()
    yield w, radio
    w.shut_down_cluster()
    await poller.stop()
    w.close()


def _spots(w, *spots) -> None:
    for call, khz, *comment in spots:
        text = comment[0] if comment else "CW"
        w._cluster_window._on_spot(parse_spot(f"DX de W3LPL-#: {khz} {call} {text} 1234Z"))
    w._cluster_window._tick()


async def _settle() -> None:
    await asyncio.sleep(0.05)


def _key(w, key, mods=None):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    event = QKeyEvent(QEvent.Type.KeyPress, key, mods or Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(w._call, event)


def _ctrl(w, key, alt=False):
    from PySide6.QtCore import Qt

    mods = Qt.KeyboardModifier.ControlModifier
    _key(w, key, mods | Qt.KeyboardModifier.AltModifier if alt else mods)


async def test_tuning_onto_a_spot_hints_and_space_takes_it(rig):
    from PySide6.QtCore import Qt

    w, radio = rig
    assert w._hint is None
    radio.tune(14_020_150)
    await _settle()
    assert w._hint_label.text().startswith("K1ABC")
    assert w._call.text() == ""  # a hint, not an entry
    _key(w, Qt.Key.Key_Space)
    assert w._call.text() == "K1ABC"
    radio.tune(14_020_250)  # zero-beating keeps it
    await _settle()
    assert w._call.text() == "K1ABC"
    radio.tune(14_022_000)  # tuning away erases it
    await _settle()
    assert w._call.text() == "" and w._hint_label.text() == ""


async def test_a_typed_call_is_not_erased_or_replaced(rig):
    from PySide6.QtCore import Qt

    w, radio = rig
    w._call.setText("N0NEW")
    radio.tune(14_020_000)
    await _settle()
    _key(w, Qt.Key.Key_Space)
    assert w._call.text() == "N0NEW"
    radio.tune(14_022_000)
    await _settle()
    assert w._call.text() == "N0NEW"


async def test_next_spot_keys_tune_and_skip_worked_and_other_modes(rig):
    from PySide6.QtCore import Qt

    w, radio = rig
    w.session.record_qso(
        call="DL1AA", freq_hz=14_025_000, mode=Mode.CW, exchange={"zone": "14"}
    )
    w._call.setText("LEFTOVER")
    assert w._run is True
    _ctrl(w, Qt.Key.Key_Down)
    await _settle()
    assert radio.freq_hz == 14_020_000
    assert w._run is False and w._call.text() == ""
    assert w._hint.call == "K1ABC"
    _ctrl(w, Qt.Key.Key_Down)
    await _settle()
    assert radio.freq_hz == 14_030_000  # DL1AA is worked
    _ctrl(w, Qt.Key.Key_Down)
    await _settle()
    assert radio.freq_hz == 14_030_000  # FT8 isn't our mode, and no wrapping
    _ctrl(w, Qt.Key.Key_Up)
    await _settle()
    assert radio.freq_hz == 14_020_000


async def test_fast_repeats_dont_lose_steps(rig):
    from PySide6.QtCore import Qt

    w, radio = rig
    for _ in range(3):
        _ctrl(w, Qt.Key.Key_Down)
    await _settle()
    assert radio.freq_hz == 14_030_000


async def test_next_multiplier_key(rig):
    from PySide6.QtCore import Qt

    w, radio = rig
    # Working the USA leaves K1ABC and K2XYZ workable but no longer multipliers.
    for call, zone in (("K5AA", "5"), ("W1AW", "5")):
        w.session.record_qso(call=call, freq_hz=14_001_000, mode=Mode.CW, exchange={"zone": zone})
    _ctrl(w, Qt.Key.Key_Down, alt=True)
    await _settle()
    assert radio.freq_hz == 14_025_000 and w._hint.call == "DL1AA"


async def test_clicking_the_map_tunes_and_double_click_loads_the_call(rig):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    w, radio = rig
    view = w._cluster_window.view
    view.resize(300, 500)
    view.set_dial(14_024_000, 300)
    view.grab()  # paints, which places the labels
    rect = next(r for r, e in view._labels if e.call == "DL1AA")
    pos = QPoint(int(rect.x()) + 5, int(rect.center().y()))
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=pos)
    await _settle()
    assert radio.freq_hz == 14_025_000
    assert w._hint.call == "DL1AA" and w._call.text() == ""
    QTest.mouseDClick(view, Qt.MouseButton.LeftButton, pos=pos)
    await _settle()
    assert w._call.text() == "DL1AA"


async def test_spot_in_another_mode_switches_the_radio(rig):
    w, radio = rig
    _spots(w, ("K3SSB", 7200, "SSB"))
    entry = next(e for e in w._bandmap.entries("40m"))
    w._work_spot(entry, True)
    await _settle()
    assert (radio.freq_hz, radio.mode) == (7_200_000, Mode.LSB)
    assert w._call.text() == "K3SSB"


async def test_jumping_out_of_run_stops_the_cq(rig):
    w, radio = rig
    await radio.send_cw("CQ CQ TEST W7ABC W7ABC TEST")
    assert radio.transmitting
    w._step_spot(+1, False)
    await _settle()
    assert not radio.transmitting


async def test_worked_station_is_marked_and_own_call_is_not_hinted(rig):
    from partyhams.ui.bandmap_view import WORKED

    w, radio = rig
    w.session.record_qso(call="K1ABC", freq_hz=14_020_000, mode=Mode.CW, exchange={"zone": "5"})
    radio.tune(14_020_000)
    await _settle()
    assert "worked" in w._hint_label.text()
    assert dict((e.call, s) for e, s in w._cluster_window.view._entries)["K1ABC"] == WORKED
    _spots(w, ("W7ABC", 14040))
    radio.tune(14_040_000)
    await _settle()
    assert w._hint is None


async def test_closing_the_window_drops_the_hint_and_is_remembered(rig):
    w, radio = rig
    saved = []
    w.on_change_cluster = lambda s: saved.append(s.window_open)
    radio.tune(14_020_000)
    await _settle()
    assert w._hint is not None and not w._hint_label.isHidden()
    w._cluster_window.close()
    w._update_hint()
    assert w._hint is None and w._hint_label.isHidden()
    assert saved[-1] is False


async def test_shutdown_with_the_log_keeps_the_window_marked_open(rig):
    w, _radio = rig
    w.shut_down_cluster()
    assert w._cluster_settings.window_open is True


def test_without_a_radio_a_spot_sets_the_band_and_shows_the_call():
    w = _window()
    w.set_cluster(ClusterSettings(window_open=True), Bandmap(), connect=False)
    _spots(w, ("K1ABC", 7020), ("K2XYZ", 7025))
    w._band.setCurrentText("40m")
    w._work_spot(w._bandmap.entries("40m")[0], False)
    assert w._band.currentText() == "40m" and w._hint.call == "K1ABC"
    w._step_spot(+1, False)
    assert w._hint.call == "K2XYZ"
    w.shut_down_cluster()


async def test_window_connects_logs_in_and_fills_the_map():
    from fake_cluster import FakeCluster

    fake = FakeCluster()
    host, port = await fake.start()
    w = _window()
    w._loop = asyncio.get_running_loop()
    settings = ClusterSettings(endpoint=f"{host}:{port}", window_open=True, autoconnect=True)
    w.set_cluster(settings, Bandmap(), connect=False)
    window = w._cluster_window
    for _ in range(100):
        await asyncio.sleep(0.01)
        if len(w._bandmap) == 2:
            break
    window._tick()
    assert fake.login == "W7ABC"
    assert window._table.rowCount() == 2
    assert "chatter" in window._console.toPlainText()
    assert w.shut_down_cluster() is True  # so a log switch reconnects
    await fake.stop()


@pytest.mark.parametrize(
    ("spot", "why"),
    [(("P5DX", 18080, "CW"), "17m"), (("K1PSK", 14071, "PSK31"), "PSK31")],
)
def test_without_a_radio_an_unlisted_band_or_mode_is_refused(spot, why):
    w = _window()
    w.set_cluster(ClusterSettings(window_open=True), Bandmap(), connect=False)
    _spots(w, spot)
    w._call.setText("N0NEW")
    before = (w._band.currentIndex(), w._mode.currentIndex())
    w._work_spot(w._bandmap.entries()[0], True)
    assert (w._band.currentIndex(), w._mode.currentIndex()) == before
    assert w._call.text() == "N0NEW"  # and the entry is untouched
    assert why in w.statusBar().currentMessage()
    w.shut_down_cluster()


async def test_next_spot_after_zero_beating_goes_on(rig):
    from PySide6.QtCore import Qt

    w, radio = rig
    _ctrl(w, Qt.Key.Key_Down)
    await _settle()
    radio.tune(14_019_950)
    await _settle()
    _ctrl(w, Qt.Key.Key_Down)
    await _settle()
    assert radio.freq_hz == 14_025_000


class _Sound:
    playing = True

    def isPlaying(self):  # noqa: N802 - Qt API
        return self.playing

    def stop(self):
        self.playing = False


async def test_a_jump_and_esc_stop_a_voice_message(rig):
    w, _radio = rig
    w._run = False
    w._sound = first = _Sound()
    w._step_spot(+1, False)
    assert not first.playing
    w._sound = second = _Sound()
    w._stop_tx()
    assert not second.playing


async def test_hint_follows_the_map_after_a_jump(rig):
    w, _radio = rig
    w._step_spot(+1, False)
    await _settle()
    assert w._hint.call == "K1ABC"
    _spots(w, ("N5NEW", 14020))  # someone new on the frequency
    assert w._hint.call == "N5NEW"
    _spots(w, ("K1ABC", 14020))  # heard there again: still the one we picked
    assert w._hint.call == "K1ABC"
    window = w._cluster_window
    for call in ("K1ABC", "N5NEW"):
        window._remove(next(e for e in w._bandmap.entries() if e.call == call))
    assert w._hint is None


async def test_a_refused_tune_puts_the_entry_back(rig):
    w, radio = rig

    async def refuse(_freq):
        raise OSError("rig says no")

    radio.set_frequency = refuse
    w._call.setText("N0NEW")
    zone = next(iter(w._exchange_edits.values()))
    zone.setText("4")
    w._work_spot(w._bandmap.entries("20m")[0], True)
    assert w._call.text() == "K1ABC"
    await _settle()
    assert (w._call.text(), zone.text()) == ("N0NEW", "4")
    assert w._hint is None and w._tune_target is None


async def test_a_radio_that_never_arrives_undoes_the_jump(rig):
    w, radio = rig

    async def ignore(_freq):
        return None

    radio.set_frequency = ignore
    w._jump_timer.setInterval(20)
    w._work_spot(w._bandmap.entries("20m")[0], True)
    await _settle()
    w._check_jump_arrived()  # what the timer fires (Qt timers don't run in this loop)
    assert w._call.text() == "" and w._hint is None


async def test_a_disconnected_radio_leaves_the_entry_alone(rig):
    w, _radio = rig
    w._on_radio_status(False, "gone")
    w._call.setText("N0NEW")
    w._step_spot(+1, False)
    assert w._call.text() == "N0NEW" and w._hint is None


async def test_editing_the_station_call_changes_the_cluster_login(rig):
    w, _radio = rig
    w.session.update_config(my_call="W0CPH", operator="", sent_exchange={"zone": "4"}, extra={})
    w.refresh()
    assert w._cluster_window._station_call == "W0CPH"
    assert w._cluster_window._login.placeholderText() == "W0CPH"


async def test_esc_and_f_keys_work_from_the_bandmap_window(rig):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence, QShortcut

    w, radio = rig
    shortcuts = {s.key().toString(): s for s in w._cluster_window.findChildren(QShortcut)}
    assert {f"F{n}" for n in range(1, 13)} <= set(shortcuts)
    shortcuts["F1"].activated.emit()
    await asyncio.sleep(0)
    assert radio.transmitting
    shortcuts[QKeySequence(Qt.Key.Key_Escape).toString()].activated.emit()
    await _settle()
    assert not radio.transmitting


def _shown(w) -> list[str]:
    return [e.call for e, _s in w._cluster_window.view._entries]


def _listed(w) -> list[str]:
    table = w._cluster_window._table
    return [table.item(r, 1).text() for r in range(table.rowCount())]


async def test_filters_apply_to_map_list_hint_and_next_spot(rig):
    w, radio = rig
    window = w._cluster_window
    radio.tune(14_025_000)
    await _settle()
    assert w._hint.call == "DL1AA"
    window._dx_continents["NA"].setChecked(True)
    assert _shown(w) == ["K1ABC", "K2XYZ"]
    assert "DL1AA" not in _listed(w)
    assert "2 of 3" in window._band_label.text()
    assert w._hint is None
    radio.tune(14_020_000)
    await _settle()
    w._step_spot(+1, False)
    await _settle()
    assert radio.freq_hz == 14_030_000  # past the hidden DL1AA
    window._filters_on.setChecked(False)
    assert _shown(w) == ["K1ABC", "DL1AA", "K2XYZ"]
    assert "DL1AA" in _listed(w)


async def test_only_new_multipliers(rig):
    w, _radio = rig
    for call in ("K5AA", "W1AW"):
        w.session.record_qso(call=call, freq_hz=14_001_000, mode=Mode.CW, exchange={"zone": "5"})
    w._cluster_window._mults_only.setChecked(True)
    assert _shown(w) == ["DL1AA"]


async def test_spots_list_leaves_out_bands_the_contest_does_not_use(rig):
    w, _radio = rig
    _spots(w, ("P5DX", 18080))
    assert "P5DX" not in _listed(w)
    w._cluster_window._contest_bands.setChecked(False)
    assert "P5DX" in _listed(w)


async def test_block_from_the_map_and_clear_filters(rig):
    w, _radio = rig
    window = w._cluster_window
    entry = window.view._entries[0][0]
    window._block(entry, False)
    assert window.settings.blocked_calls == ["K1ABC"] and "K1ABC" not in _shown(w)
    window._block(window.view._entries[0][0], True)
    assert window.settings.blocked_spotters == ["W3LPL"] and _shown(w) == []
    window._blocked_spotters.setText("")
    window._source.setCurrentIndex(window._source.findData("people"))
    assert _shown(w) == []
    window._clear_filters()
    assert _shown(w) == ["DL1AA", "K2XYZ"]  # K1ABC stays blocked


def _node_names(window) -> list[str]:
    return [window._nodes.item(r, 1).text() for r in range(window._nodes.rowCount())]


async def test_cluster_table_finds_sorts_and_keeps_favorites_on_top(rig):
    w, _radio = rig
    window = w._cluster_window
    window._search.setText("uk spider")
    assert _node_names(window) == ["G3LRS", "GB7DJK", "GB7MBC"]
    window._search.setText("")
    window.settings.node_rates.update({"w3lpl.net:7373": 90, "dxc.ai9t.com:7300": 200})
    window._sort_nodes(6)
    assert _node_names(window)[:2] == ["AI9T", "W3LPL"]
    row = _node_names(window).index("HamQTH")
    window._node_clicked(row, 0)
    assert _node_names(window)[:3] == ["HamQTH", "AI9T", "W3LPL"]
    window._reach = {"w3lpl.net:7373": 80, "dxc.ai9t.com:7300": None}
    window._sort_nodes(5)
    assert _node_names(window)[:2] == ["HamQTH", "W3LPL"]  # no answer sorts last


async def test_selecting_adding_and_removing_a_cluster(rig):
    w, _radio = rig
    window = w._cluster_window
    window._host_field.setText("my.node:7300")
    window._add_custom()
    assert window.settings.endpoint == "my.node:7300"
    assert window._use_btn.text() == "Connect to my.node"
    assert window._forget_btn.isEnabled() and not window._ask_skimmer.isEnabled()
    window._remove_custom()
    assert window.settings.custom == [] and window.settings.endpoint == "dxc.ve7cc.net:23"
    assert window._ask_skimmer.isEnabled() and not window._forget_btn.isEnabled()
    window._nodes.selectRow(_node_names(window).index("NC7J"))
    assert window.settings.endpoint == "dxc.nc7j.com:7373"


async def test_ask_for_skimmer_spots_is_sent_after_login_and_when_changed(rig, monkeypatch):
    import partyhams.ui.cluster_window as cw

    w, _radio = rig
    window = w._cluster_window
    window._loop = asyncio.get_running_loop()
    made = []

    class Client:
        logged_in, login_at, commands_due = True, 0.0, False

        def __init__(self, *args, commands, **_kw):
            self._commands, self.sent = commands, []
            made.append((args[0], self))

        @property
        def commands(self):
            return self._commands()

        async def run_forever(self):
            await asyncio.sleep(10)

        async def disconnect(self):
            pass

        async def send(self, text):
            self.sent.append(text)

    monkeypatch.setattr(cw, "ClusterClient", Client)
    window._ask_skimmer.setChecked(True)
    window._commands.setPlainText("set/noft8")
    window.connect_to("dxc.ve7cc.net:23")
    assert made[-1][1].commands == ["set/skimmer", "set/noft8"]
    window._ask_skimmer.setChecked(False)
    await _settle()
    assert made[-1][1].sent == ["set/noskimmer"]
    assert made[-1][1].commands == ["set/noft8"]  # what a reconnect would send now
    window.connect_to("w3lpl.net:7373")  # switches straight over
    assert made[-1][0] == "w3lpl.net" and made[-1][1].commands == ["set/noft8"]
    assert any(name == "● W3LPL" for name in _node_names(window))


async def test_check_reports_reply_times_and_survives_a_bad_host_name(rig, monkeypatch):
    from fake_cluster import FakeCluster

    fake = FakeCluster()
    host, port = await fake.start()
    w, _radio = rig
    window = w._cluster_window
    good, bad = f"{host}:{port}", "bad..name:23"
    nodes = [node_for(good), node_for(bad)]
    monkeypatch.setattr(window, "_listed_nodes", lambda: nodes)
    await window._do_check_nodes()
    assert isinstance(window._reach[good], int) and window._reach[bad] is None
    await fake.stop()


async def test_node_rate_is_measured_and_saved(rig):
    from types import SimpleNamespace

    w, _radio = rig
    window = w._cluster_window
    now = time.monotonic()
    window._client = SimpleNamespace(logged_in=True, login_at=now - 120)
    window._live_endpoint = "w3lpl.net:7373"
    window._spot_times.clear()
    window._spot_times.extend([now - 1000] + [now - 60] * 100)
    window._rate_node()
    window._client = None
    assert window.settings.node_rates["w3lpl.net:7373"] == 50


def _use_directory(window, fetch) -> None:
    window.directory = NodeDirectory(fetch=fetch)


def _cell(window, name: str, column: int) -> str:
    return window._nodes.item(_node_names(window).index(name), column).text()


async def test_opening_the_clusters_tab_fetches_the_list_once(rig):
    import json

    from test_cluster_directory import ROWS

    w, _radio = rig
    window = w._cluster_window
    window._loop = asyncio.get_running_loop()
    fetched = []

    def fetch():
        fetched.append(1)
        return json.dumps(ROWS)

    _use_directory(window, fetch)
    assert fetched == []
    for _ in range(2):
        window._tabs.setCurrentWidget(window._clusters_tab)
        await _settle()
        window._tabs.setCurrentIndex(0)
    assert fetched == [1]
    # VE7CC is already in the library: described, not listed twice.
    assert (_cell(window, "VE7CC", 3), _cell(window, "VE7CC", 4)) == ("100%", "1,022")
    assert "VE7CC-1" not in _node_names(window)
    assert (_cell(window, "K3LR", 3), _cell(window, "K3LR", 4)) == ("99%", "")
    assert "hamcluster.net" in window._nodes_note.text()

    window._sort_nodes(3)
    assert _node_names(window)[-1] not in ("VE7CC", "K3LR", "9A0DXC")  # unknowns last
    window._region.setCurrentIndex(window._region.findData("EU"))
    names = _node_names(window)
    assert "9A0DXC" in names and "G3LRS" in names
    assert "VE7CC" not in names and "K3LR" not in names


async def test_no_internet_leaves_the_built_in_clusters(rig):
    w, _radio = rig
    window = w._cluster_window
    window._loop = asyncio.get_running_loop()

    def fetch():
        raise OSError("offline")

    _use_directory(window, fetch)
    window._tabs.setCurrentWidget(window._clusters_tab)
    await _settle()
    assert "Couldn't get uptimes" in window._nodes_note.text()
    assert "W3LPL" in _node_names(window)


async def test_a_favorite_from_the_list_stays_when_the_list_is_gone(rig):
    w, _radio = rig
    window = w._cluster_window
    window.settings.favorites = ["dx.k3lr.com:7373"]
    window._fill_nodes()
    assert _node_names(window)[0] == "dx.k3lr.com"
    assert window.settings.custom == []  # not mistaken for one the user added


async def _pota_window(rows, contest="pota"):
    """A log on 14.010 CW whose cluster window is fed ``rows`` as POTA's list."""
    import json

    from PySide6.QtWidgets import QApplication

    from partyhams.ui.main_window import MainWindow

    QApplication.instance() or QApplication([])
    session = build_session(
        contest_id=contest, my_call="W7ABC", sent_exchange={}, network=None, db_path=":memory:"
    )
    w = MainWindow(session)
    w._loop = asyncio.get_running_loop()
    radio = SimRadio(freq_hz=14_010_000)
    poller = RadioPoller(radio, interval=0.01)
    await poller.start()
    w.set_poller(poller)
    w.set_cluster(ClusterSettings(window_open=True), Bandmap(), connect=False)
    fetched = []

    def fetch():
        fetched.append(1)
        return json.dumps(rows)

    w._cluster_window.fetch_pota = fetch
    for _ in range(2):  # fetch, then draw
        w._cluster_window._tick()
        await _settle()
    w._cluster_window._tick()
    return w, radio, poller, fetched


async def _close(w, poller) -> None:
    w.shut_down_cluster()
    await poller.stop()
    w.close()


async def test_pota_log_shows_activators_without_a_cluster_and_fills_the_park():
    from datetime import UTC, datetime

    from PySide6.QtCore import Qt
    from test_pota_spots import row

    now = datetime.now(UTC).isoformat()
    w, radio, poller, fetched = await _pota_window([row(spotTime=now)])
    window = w._cluster_window
    assert fetched == [1]  # not on every tick
    assert _shown(w) == ["K1ABC"] and _listed(w) == ["K1ABC"]
    assert "1 activator at" in window._pota_note.text() and not window.connected
    _ctrl(w, Qt.Key.Key_Down)
    await _settle()
    assert radio.freq_hz == 14_044_000
    assert w._hint_label.text() == "K1ABC  US-1234  new park"
    _key(w, Qt.Key.Key_Space)
    fields = w._exchange_edits
    assert (w._call.text(), fields["park"].text(), fields["state"].text()) == (
        "K1ABC", "US-1234", "OH"
    )  # fmt: skip
    w._call.setText("K9OTHER")  # not them after all
    assert (fields["park"].text(), fields["state"].text()) == ("", "")
    await _close(w, poller)


async def test_taking_a_pota_call_keeps_what_was_already_typed():
    from datetime import UTC, datetime

    from test_pota_spots import row

    now = datetime.now(UTC).isoformat()
    w, _radio, poller, _fetched = await _pota_window([row(spotTime=now)])
    w._exchange_edits["state"].setText("WV")
    w._load_spot_call(w._bandmap.entries()[0])
    assert w._exchange_edits["state"].text() == "WV"
    await _close(w, poller)


async def test_pota_is_off_in_other_logs_until_ticked_and_remembered_separately():
    from datetime import UTC, datetime

    from test_pota_spots import row

    now = datetime.now(UTC).isoformat()
    w, _radio, poller, fetched = await _pota_window([row(spotTime=now)], "cq-ww-cw")
    window = w._cluster_window
    assert fetched == [] and window._pota_note.isHidden()
    window._show_pota.setChecked(True)
    window._tick()
    await _settle()
    window._tick()
    assert _shown(w) == ["K1ABC"]
    assert window.settings.pota_in_other_logs and window.settings.pota_in_pota_logs
    window._show_pota.setChecked(False)
    window._tick()
    assert _shown(w) == []
    await _close(w, poller)


async def test_a_failed_pota_fetch_keeps_the_spots_and_says_so():
    from datetime import UTC, datetime

    from test_pota_spots import row

    now = datetime.now(UTC).isoformat()
    w, _radio, poller, _fetched = await _pota_window([row(spotTime=now)])
    window = w._cluster_window

    def offline():
        raise OSError("offline")

    window.fetch_pota = offline
    window._pota_tried = float("-inf")
    window._tick()
    await _settle()
    window._tick()
    assert "couldn't get spots" in window._pota_note.text()
    assert _shown(w) == ["K1ABC"]
    await _close(w, poller)


async def test_fine_tuning_straight_after_a_jump_keeps_the_call(rig):
    w, radio = rig
    w._work_spot(w._bandmap.entries("20m")[0], True)
    w._bump_tune(-1)  # before the radio has been seen to arrive
    await _settle()
    assert radio.freq_hz == 14_019_950
    w._check_jump_arrived()
    assert w._call.text() == "K1ABC"
    assert "didn't move" not in w.statusBar().currentMessage()


async def test_clicking_the_scale_stops_the_cq(rig):
    w, radio = rig
    w._run = True
    w._autocq = w._autocq_calling = True
    await radio.send_cw("CQ CQ TEST W7ABC W7ABC TEST")
    w._tune_from_bandmap(14_060_000)
    await _settle()
    assert radio.freq_hz == 14_060_000
    assert not radio.transmitting and not w._autocq_calling


async def test_reopening_with_the_log_gives_the_keyboard_back(rig, monkeypatch):
    w, _radio = rig
    w.shut_down_cluster()
    calls = []
    monkeypatch.setattr(w, "activateWindow", lambda: calls.append(w._cluster_window.isVisible()))
    w.set_cluster(ClusterSettings(window_open=True), Bandmap(), connect=False)
    assert calls == [True]  # after the cluster window was shown


async def test_stepping_skips_our_own_call(rig):
    w, radio = rig
    _spots(w, ("W7ABC", 14015))
    assert "W7ABC" not in _shown(w) and "W7ABC" not in _listed(w)
    w._step_spot(+1, False)
    await _settle()
    assert radio.freq_hz == 14_020_000


async def test_cw_contest_keeps_uncommented_spots_above_the_cw_segment(rig):
    w, _radio = rig
    _spots(w, ("P5DX", 14085, "599 tnx"))
    assert "P5DX" in _shown(w)


async def test_only_pota_does_not_blank_other_logs(rig):
    w, _radio = rig
    window = w._cluster_window
    assert not window._pota_only.isEnabled()
    window._pota_only.setChecked(True)
    assert _shown(w) == ["K1ABC", "DL1AA", "K2XYZ"]
    window._show_pota.setChecked(True)  # now there can be POTA spots to choose
    assert window._pota_only.isEnabled() and _shown(w) == []


async def test_rate_ignores_spots_from_before_a_reconnect(rig):
    from types import SimpleNamespace

    w, _radio = rig
    window = w._cluster_window
    now = time.monotonic()
    window._client = SimpleNamespace(logged_in=True, login_at=now - 120)
    window._live_endpoint = "w3lpl.net:7373"
    window._spot_times.clear()
    window._spot_times.extend([now - 200] * 500 + [now - 30] * 100)
    window._rate_node()
    window._client = None
    assert window.settings.node_rates["w3lpl.net:7373"] == 50
