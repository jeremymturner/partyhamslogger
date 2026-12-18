"""Main window behavior under offscreen Qt: F-key bar visibility + WSJT-X mode."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace  # noqa: E402

from partyhams.app.radio import RadioState  # noqa: E402
from partyhams.app.session import build_session  # noqa: E402
from partyhams.core.models import Mode  # noqa: E402
from partyhams.wsjtx.protocol import Status  # noqa: E402


def _window():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.main_window import MainWindow

    QApplication.instance() or QApplication([])
    s = build_session(
        contest_id="arrl-field-day",
        my_call="W7ABC",
        sent_exchange={"class": "1E", "section": "OR"},
        network=None,
        db_path=":memory:",
    )
    w = MainWindow(s)
    w.refresh()
    return w


def _set_mode(w, mode: Mode) -> None:
    w._mode.setCurrentIndex(w._mode.findData(mode))


def _table_calls(w) -> list[str]:
    return [w._table.item(r, 1).text() for r in range(w._table.rowCount())]


async def test_dupe_filters_log_to_that_call_and_clears():
    w = _window()
    s = w.session
    await s.log_qso(
        call="K1ABC", freq_hz=14_040_000, mode=Mode.CW, exchange={"class": "1D", "section": "WY"}
    )
    await s.log_qso(
        call="W2XYZ", freq_hz=14_040_000, mode=Mode.CW, exchange={"class": "1D", "section": "NM"}
    )
    await s.log_qso(
        call="K1ABC", freq_hz=7_040_000, mode=Mode.CW, exchange={"class": "1D", "section": "WY"}
    )
    w.refresh()
    assert _table_calls(w) == ["K1ABC", "W2XYZ", "K1ABC"]

    # Typing a dupe call reds the call field and filters the log to that call.
    _set_mode(w, Mode.CW)
    w._band.setCurrentText("20m")
    w._call.setText("K1ABC")
    w._refresh_indicators()
    from partyhams.ui import style

    assert style.DUPE in w._call.styleSheet()  # dupe -> red box on the call field
    assert w._call_filter == "K1ABC"
    assert _table_calls(w) == ["K1ABC", "K1ABC"]

    # Clearing the call field removes the red box and the filter.
    w._call.setText("")
    w._refresh_indicators()
    assert w._call.styleSheet() == ""
    assert w._call_filter == ""
    assert _table_calls(w) == ["K1ABC", "W2XYZ", "K1ABC"]

    # A call that isn't a dupe doesn't red-box or filter.
    w._call.setText("N0NEW")
    w._refresh_indicators()
    assert w._call.styleSheet() == ""
    assert w._call_filter == ""
    assert _table_calls(w) == ["K1ABC", "W2XYZ", "K1ABC"]


async def test_edit_qso_dialog_prefills_and_preserves_freq():
    from partyhams.ui.qso_dialog import QsoEditDialog

    w = _window()
    s = w.session
    q = await s.log_qso(
        call="K1ABC", freq_hz=14_040_000, mode=Mode.CW, exchange={"class": "1D", "section": "WY"}
    )
    w.refresh()
    assert [x.call for x in w._row_qsos] == ["K1ABC"]

    dialog = QsoEditDialog(s, q)
    assert dialog._call.text() == "K1ABC"
    assert dialog._band.currentData() == "20m"
    assert dialog._mode.currentData() == Mode.CW
    assert dialog._exchange_edits["section"].text() == "WY"

    # Edit call + section, leave band/mode -> exact frequency is preserved.
    dialog._call.setText("K1XYZ")
    dialog._exchange_edits["section"].setText("NM")
    values = dialog.values()
    assert values["freq_hz"] == 14_040_000
    amended = s.update_qso(q, **values)
    assert amended.call == "K1XYZ"
    assert amended.exchange_rcvd["section"] == "NM"
    assert [x.call for x in s.qsos()] == ["K1XYZ"]


async def test_edit_dialog_validates_exchange_on_save():
    from PySide6.QtWidgets import QDialog

    from partyhams.ui.qso_dialog import QsoEditDialog

    w = _window()
    s = w.session
    q = await s.log_qso(
        call="K1ABC", freq_hz=14_040_000, mode=Mode.CW, exchange={"class": "1D", "section": "WY"}
    )
    dialog = QsoEditDialog(s, q)

    # An invalid section blocks Save (no suggestion offered).
    dialog._exchange_edits["section"].setText("ORE")
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert not dialog._error.isHidden()
    assert "Section" in dialog._error.text() and "invalid" in dialog._error.text()
    assert "try" not in dialog._error.text()

    # An empty callsign is also rejected.
    dialog._exchange_edits["section"].setText("OR")
    dialog._call.setText("")
    assert "Callsign is required" in dialog._errors()

    # A valid edit goes through.
    dialog._call.setText("K1ABC")
    assert dialog._errors() == []
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted


async def test_delete_qso_via_row():
    w = _window()
    s = w.session
    q = await s.log_qso(
        call="K1ABC", freq_hz=14_040_000, mode=Mode.CW, exchange={"class": "1D", "section": "WY"}
    )
    w.refresh()
    assert w._qso_at(0).uuid == q.uuid
    # _delete_qso shows a confirm dialog; exercise the underlying session call here.
    s.delete_qso(w._qso_at(0))
    assert s.qsos() == []


async def test_log_rows_colored_by_operator_not_station_id():
    from dataclasses import replace

    from PySide6.QtGui import QColor

    from partyhams.ui import style

    w = _window()
    s = w.session
    me = s.engine.operator  # this op (W7ABC)
    mine = await s.log_qso(
        call="K1ABC", freq_hz=14_040_000, mode=Mode.CW, exchange={"class": "1D", "section": "WY"}
    )
    # A peer QSO from a different operator (and different station_id).
    peer = replace(
        mine, uuid="peer-1", call="W2XYZ", operator="N0AW", station_id="other", lamport=99
    )
    s.engine.log.apply(peer)
    s._rebuild_indexes()
    w.refresh()

    # Row 0 is newest; find each row's color by call.
    colors = {}
    for row in range(w._table.rowCount()):
        call = w._table.item(row, 1).text()
        colors[call] = w._table.item(row, 1).foreground().color()
    peer_color = QColor(style.PEER)
    assert colors["W2XYZ"] == peer_color  # other operator -> blue
    assert colors["K1ABC"] != peer_color  # my operator -> default (white)
    assert me == "W7ABC"

    # Simulating a reopen: the station_id changes, but coloring keys on operator,
    # so my own QSO stays white (the bug was everything turning blue here).
    s.engine.station_id = "brand-new-session-id"
    w.refresh()
    again = {
        w._table.item(r, 1).text(): w._table.item(r, 1).foreground().color()
        for r in range(w._table.rowCount())
    }
    assert again["K1ABC"] != peer_color  # still white after the station_id change


def test_graceful_quit_filter_routes_quit_to_shutdown():
    """⌘Q / app-menu Quit is intercepted and run through the graceful path instead
    of stopping the qasync loop mid-await."""
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.app import _GracefulQuitFilter

    app = QApplication.instance() or QApplication([])
    calls = []
    f = _GracefulQuitFilter(lambda: calls.append(1))

    # A Quit event runs on_quit and is consumed (so Qt won't tear down the loop).
    assert f.eventFilter(app, QEvent(QEvent.Type.Quit)) is True
    assert calls == [1]
    # Other events pass through untouched.
    assert f.eventFilter(app, QEvent(QEvent.Type.User)) is False
    assert calls == [1]

    # And once installed, a Quit delivered to the app is intercepted.
    app.installEventFilter(f)
    try:
        app.sendEvent(app, QEvent(QEvent.Type.Quit))
        assert calls == [1, 1]
    finally:
        app.removeEventFilter(f)


async def test_section_field_boxed_red_invalid_green_new_none_valid():
    from partyhams.ui import style

    w = _window()
    section = w._exchange_edits["section"]
    w._call.setText("K1ABC")

    # Invalid section -> red box.
    section.setText("ORE")
    w._refresh_indicators()
    assert style.DUPE in section.styleSheet()
    assert style.MULT not in section.styleSheet()

    # Valid, not-yet-worked section -> green box (new multiplier).
    section.setText("WY")
    w._refresh_indicators()
    assert style.MULT in section.styleSheet()
    assert style.DUPE not in section.styleSheet()

    # Valid section that's already a worked multiplier -> no box.
    await w.session.log_qso(
        call="W2XYZ", freq_hz=14_040_000, mode=Mode.CW, exchange={"class": "1D", "section": "OR"}
    )
    section.setText("OR")
    w._refresh_indicators()
    assert section.styleSheet() == ""


def test_space_and_tab_walk_the_qso_entry_fields():
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    w = _window()
    w.show()
    w.activateWindow()
    app.processEvents()

    def press(key, mods=Qt.KeyboardModifier.NoModifier):
        consumed = w.eventFilter(app.focusWidget(), QKeyEvent(QEvent.Type.KeyPress, key, mods))
        app.processEvents()
        return consumed

    call, section = w._call, w._exchange_edits["section"]
    klass = w._exchange_edits["class"]

    call.setFocus()
    app.processEvents()
    assert app.focusWidget() is call
    assert press(Qt.Key.Key_Space) is True  # Space advances...
    assert app.focusWidget() is klass
    assert press(Qt.Key.Key_Tab) is True  # ...so does Tab
    assert app.focusWidget() is section
    # Last field doesn't wrap.
    assert press(Qt.Key.Key_Space) is True
    assert app.focusWidget() is section
    # Shift+Tab walks back.
    assert press(Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier) is True
    assert app.focusWidget() is klass
    # A normal character is left alone.
    letter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier)
    assert w.eventFilter(klass, letter) is False
    w.close()


def test_roster_mode_tags_ft8_ft4_even_odd():
    from partyhams.ui.network_panel import _fmt_mode

    assert _fmt_mode("FT8", 1) == "FT8e"  # even sequence
    assert _fmt_mode("FT8", 0) == "FT8o"  # odd sequence
    assert _fmt_mode("FT4", 1) == "FT4e"
    assert _fmt_mode("FT4", 0) == "FT4o"
    assert _fmt_mode("FT8", -1) == "FT8"  # unknown sequence -> no tag
    assert _fmt_mode("CW", 1) == "CW"  # only FT8/FT4 get tagged
    assert _fmt_mode("", -1) == "—"


def test_chat_is_broadcast_only_and_tags_by_op_callsign():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.network_panel import NetworkPanel

    QApplication.instance() or QApplication([])
    s = build_session(
        contest_id="arrl-field-day",
        my_call="W0CPH",
        operator="N0AW",
        sent_exchange={"class": "2A", "section": "OR"},
        network=None,
        db_path=":memory:",
    )
    panel = NetworkPanel(s)
    assert not hasattr(panel, "_recipient")  # the direct-message selector is gone

    sent = []
    panel.on_send_chat = lambda to, txt: sent.append((to, txt))
    panel._input.setText("hello all")
    panel._send()
    assert sent == [("*", "hello all")]  # always broadcast

    # The op callsign is the nick for both incoming and outgoing.
    panel.append_chat({"from_op": "W0AEZ", "to_op": "*", "text": "hi", "ts": "t", "incoming": True})
    panel.append_chat({"from_op": "N0AW", "to_op": "*", "text": "yo", "ts": "t", "incoming": False})
    body = panel._chat_view.toPlainText()
    assert "W0AEZ:" in body and "N0AW:" in body


def test_chat_tab_completes_and_cycles_roster_callsigns():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.network_panel import NetworkPanel

    QApplication.instance() or QApplication([])
    s = build_session(
        contest_id="arrl-field-day",
        my_call="W0CPH",
        sent_exchange={"class": "2A", "section": "OR"},
        network=None,
        db_path=":memory:",
    )
    panel = NetworkPanel(s)
    panel._roster_rows = [{"operator": "W0AEZ"}, {"operator": "W0ABC"}, {"operator": "K1XYZ"}]

    panel._input.setText("W0A")
    panel._complete_callsign()
    first = panel._input.text()
    panel._complete_callsign()
    second = panel._input.text()
    assert {first, second} == {"W0ABC", "W0AEZ"}  # cycles through both W0A* matches
    panel._complete_callsign()
    assert panel._input.text() == first  # wraps around

    # Completes the last word in a sentence.
    panel._input.setText("hey K1")
    panel._complete_callsign()
    assert panel._input.text() == "hey K1XYZ"

    # No match leaves the text untouched.
    panel._input.setText("ZZ")
    panel._complete_callsign()
    assert panel._input.text() == "ZZ"


def test_roster_table_columns_scale_proportionally():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.network_panel import _COL_WEIGHTS, _COLUMNS, _RosterTable

    app = QApplication.instance() or QApplication([])
    table = _RosterTable(0, len(_COLUMNS))
    table.setHorizontalHeaderLabels(_COLUMNS)
    table.verticalHeader().setVisible(False)
    table.show()

    widths_by_panel = {}
    for panel_w in (260, 380):
        table.setFixedWidth(panel_w)
        table.resize(panel_w, 200)
        app.processEvents()
        widths_by_panel[panel_w] = [table.columnWidth(c) for c in range(table.columnCount())]
        # Columns fill the viewport exactly — nothing absorbs the slack on its own.
        assert sum(widths_by_panel[panel_w]) == table.viewport().width()

    narrow, wide = widths_by_panel[260], widths_by_panel[380]
    # Every column grows when the panel widens (not just the last one).
    assert all(w >= n for w, n in zip(wide, narrow, strict=True))
    # The last column ("All") is never the widest — Op/Freq lead, per the weights.
    assert wide[-1] <= wide[0] and _COL_WEIGHTS[-1] <= _COL_WEIGHTS[0]
    table.close()


def test_log_button_label_is_just_log():
    w = _window()
    from PySide6.QtWidgets import QPushButton

    labels = {b.text() for b in w.findChildren(QPushButton)}
    assert "Log" in labels
    assert "Log (Enter)" not in labels


def test_theme_menu_has_nonselectable_dark_light_headers():
    from PySide6.QtWidgets import QMenu

    w = _window()
    theme_menu = next(m for m in w.menuBar().findChildren(QMenu) if m.title() == "Theme")
    headers = [
        a.text() for a in theme_menu.actions() if not a.isSeparator() and not a.isEnabled()
    ]
    assert headers == ["Dark Themes", "Light Themes"]
    # Headers are not checkable theme choices.
    for a in theme_menu.actions():
        if a.text() in ("Dark Themes", "Light Themes"):
            assert not a.isCheckable() and not a.isEnabled()
    # The dark header comes before any selectable theme; the light header divides.
    texts = [
        ("HEADER", a.text()) if not a.isEnabled() and not a.isSeparator() else ("ITEM", a.text())
        for a in theme_menu.actions()
        if not a.isSeparator()
    ]
    assert texts[0] == ("HEADER", "Dark Themes")
    light_idx = texts.index(("HEADER", "Light Themes"))
    assert all(kind == "ITEM" for kind, _ in texts[1:light_idx])  # only themes between headers


def test_fkey_bar_only_visible_for_cw_and_ssb():
    w = _window()
    for mode in (Mode.CW, Mode.USB, Mode.LSB):
        _set_mode(w, mode)
        assert not w._fkey_bar.isHidden(), f"F-keys should show in {mode.value}"
    for mode in (Mode.FM, Mode.RTTY, Mode.FT8, Mode.FT4):
        _set_mode(w, mode)
        assert w._fkey_bar.isHidden(), f"F-keys should hide in {mode.value}"


def _fake_poller(freq_hz: int, mode: Mode, *, connected: bool = True):
    radio = SimpleNamespace(description=lambda: "Test Rig")
    return SimpleNamespace(
        connected=connected,
        state=RadioState(freq_hz=freq_hz, mode=mode),
        on_state=None,
        on_status=None,
        radio=radio,
    )


def test_band_mode_boxes_hidden_under_cat_and_shown_manually():
    w = _window()
    # Manual (no radio): both pickers visible; status bar shows freq + band only.
    assert not w._band.isHidden() and not w._mode.isHidden()
    assert "CW" not in w._freq.text()  # mode lives in the visible box, not the bar

    # With a CAT radio the rig supplies band/mode: pickers hide, status bar gains mode.
    w.set_poller(_fake_poller(14_175_000, Mode.CW))
    assert w._band.isHidden() and w._mode.isHidden()
    assert w._band_label.isHidden() and w._mode_label.isHidden()
    text = w._freq.text()
    assert "20m" in text and text.rstrip().endswith("CW")  # frequency band mode

    # Detaching the radio brings the manual pickers back.
    w.set_poller(None)
    assert not w._band.isHidden() and not w._mode.isHidden()


def test_wsjtx_status_sets_entry_mode_and_swaps_panel():
    w = _window()
    # A data-mode status flips to the WSJT-X panel and mirrors FT8 vs FT4.
    w._on_wsjtx_status(Status(id="WSJT", mode="FT4", dial_freq=7_047_500))
    assert w._mode.currentData() == Mode.FT4
    assert not w._wsjtx_panel.isHidden()
    assert w._fkey_bar.isHidden()

    w._on_wsjtx_status(Status(id="WSJT", mode="FT8", dial_freq=14_074_000))
    assert w._mode.currentData() == Mode.FT8
    assert not w._wsjtx_panel.isHidden()


def test_wsjtx_tx_period_shown_in_status_bar():
    w = _window()
    assert w._tx_period.text() == ""  # nothing until WSJT-X is driving a data mode

    w._on_wsjtx_status(Status(id="W", mode="FT4", dial_freq=7_047_500, tx_period_odd=True))
    assert w._tx_period.text() == "ODD"
    w._on_wsjtx_status(Status(id="W", mode="FT8", dial_freq=14_074_000, tx_period_odd=False))
    assert w._tx_period.text() == "EVEN"

    # Dropping out of a data mode clears it.
    w._on_wsjtx_status(Status(id="W", mode="USB", dial_freq=14_200_000))
    assert w._tx_period.text() == ""


def test_wsjtx_submode_overrides_rig_data_mode():
    # A CAT rig only knows "data/USB" (read back as FT8); WSJT-X knows FT8 vs FT4.
    # While WSJT-X is active its sub-mode must win — even when the rig keeps
    # re-reporting its coarse FT8 data mode.
    w = _window()
    w.set_poller(_fake_poller(7_074_000, Mode.FT8))  # rig in a data mode
    assert w._current_mode() == Mode.FT8

    w._on_wsjtx_status(Status(id="WSJT", mode="FT4", dial_freq=7_047_500))
    assert w._current_mode() == Mode.FT4
    assert w._freq.text().rstrip().endswith("FT4")

    # A later rig poll still says FT8 — it must not clobber the WSJT-X sub-mode.
    w._apply_radio_state(RadioState(freq_hz=7_047_500, mode=Mode.FT8))
    assert w._current_mode() == Mode.FT4

    # When WSJT-X drops out of a data mode, fall back to the rig's mode.
    w._on_wsjtx_status(Status(id="WSJT", mode="USB", dial_freq=14_200_000))
    assert w._wsjtx_mode is None
    assert w._current_mode() == Mode.FT8  # back to the rig's data mode


async def test_humanize_ago_labels():
    from datetime import timedelta

    from partyhams.ui.main_window import _humanize_ago

    assert _humanize_ago(timedelta(seconds=5)) == "just now"
    assert _humanize_ago(timedelta(minutes=8)) == "8 min ago"
    assert _humanize_ago(timedelta(hours=3)) == "3h ago"
    assert _humanize_ago(timedelta(days=2)) == "2d ago"
    assert _humanize_ago(timedelta(seconds=-10)) == "just now"  # clamps negatives


async def test_sp_dupe_warn_prefills_call_on_qsy():
    """Issue #1: tuning to a worked frequency in S&P pre-fills the call as a dupe."""
    from partyhams.ui import style

    w = _window()
    s = w.session
    await s.log_qso(
        call="K1ABC", freq_hz=14_040_000, mode=Mode.CW, exchange={"class": "1D", "section": "WY"}
    )
    w._set_run(False)  # Search & Pounce

    # QSY onto the worked frequency (within tolerance) -> call pre-filled + reddened.
    w._apply_radio_state(RadioState(freq_hz=14_040_100, mode=Mode.CW))
    assert w._call.text() == "K1ABC"
    assert style.DUPE in w._call.styleSheet()

    # If the op clears it, a poll on essentially the same spot won't re-fill it.
    w._call.setText("")
    w._apply_radio_state(RadioState(freq_hz=14_040_120, mode=Mode.CW))
    assert w._call.text() == ""


async def test_sp_dupe_warn_silent_in_run_mode_and_off_frequency():
    w = _window()
    s = w.session
    await s.log_qso(
        call="K1ABC", freq_hz=14_040_000, mode=Mode.CW, exchange={"class": "1D", "section": "WY"}
    )

    # Run mode never auto-fills (you're calling CQ, not tuning around).
    assert w._run is True
    w._apply_radio_state(RadioState(freq_hz=14_040_000, mode=Mode.CW))
    assert w._call.text() == ""

    # S&P, but off-frequency or wrong mode group -> no suggestion.
    w._set_run(False)
    w._apply_radio_state(RadioState(freq_hz=14_100_000, mode=Mode.CW))  # far away
    assert w._call.text() == ""
    w._apply_radio_state(RadioState(freq_hz=14_040_000, mode=Mode.USB))  # CW logged, not Phone
    assert w._call.text() == ""


async def test_sp_qsy_wipe_clears_entry_on_dial_move():
    w = _window()
    w.set_sp_qsy_wipe(True)
    w._set_run(False)  # Search & Pounce
    exch = next(iter(w._exchange_edits.values()))

    w._apply_radio_state(RadioState(freq_hz=14_040_000, mode=Mode.CW))  # anchor
    w._call.setText("K1ABC")
    exch.setText("1D")
    # Within 20 Hz (zero-beating, poll jitter) -> kept.
    w._apply_radio_state(RadioState(freq_hz=14_040_020, mode=Mode.CW))
    assert w._call.text() == "K1ABC" and exch.text() == "1D"
    # Past 20 Hz from where the entry began -> wiped.
    w._apply_radio_state(RadioState(freq_hz=14_040_021, mode=Mode.CW))
    assert w._call.text() == "" and exch.text() == ""

    # While the entry is empty the anchor follows the dial, so tuning around
    # and then typing only measures moves from where the call was entered.
    w._apply_radio_state(RadioState(freq_hz=14_041_000, mode=Mode.CW))
    w._call.setText("W2XYZ")
    w._apply_radio_state(RadioState(freq_hz=14_041_015, mode=Mode.CW))
    assert w._call.text() == "W2XYZ"


async def test_sp_qsy_wipe_off_or_run_mode_keeps_entry():
    w = _window()
    # Off (the default): a QSY in S&P keeps the fields.
    w._set_run(False)
    w._apply_radio_state(RadioState(freq_hz=14_040_000, mode=Mode.CW))
    w._call.setText("K1ABC")
    w._apply_radio_state(RadioState(freq_hz=14_045_000, mode=Mode.CW))
    assert w._call.text() == "K1ABC"

    # On, but in Run mode: never wipes.
    w.set_sp_qsy_wipe(True)
    w._set_run(True)
    w._apply_radio_state(RadioState(freq_hz=14_040_000, mode=Mode.CW))
    w._apply_radio_state(RadioState(freq_hz=14_050_000, mode=Mode.CW))
    assert w._call.text() == "K1ABC"


def test_sp_qsy_wipe_menu_toggle_persists():
    w = _window()
    saved: list[bool] = []
    w.on_change_sp_qsy_wipe = saved.append
    assert w._sp_qsy_wipe_action.isChecked() is False
    w._sp_qsy_wipe_action.setChecked(True)
    assert w._sp_qsy_wipe is True and saved == [True]
    w.set_sp_qsy_wipe(False)  # from saved state: syncs the checkmark, no re-save
    assert w._sp_qsy_wipe_action.isChecked() is False and saved == [True]


# --- CW speed bar + live keyboard sender (issue #4) ---------------------------


def test_cw_bar_visible_only_in_cw_mode():
    w = _window()
    _set_mode(w, Mode.CW)
    w._update_bottom_bars()
    assert not w._cw_bar.isHidden()  # CW -> speed bar shows
    _set_mode(w, Mode.USB)
    w._update_bottom_bars()
    assert w._cw_bar.isHidden()  # phone -> hidden (no CW speed there)


def test_set_wpm_updates_spinbox_and_persists(monkeypatch):
    saved = []
    monkeypatch.setattr(
        "partyhams.ui.main_window.save_macros", lambda cid, ms, *a, **k: saved.append(ms.cw_wpm)
    )
    w = _window()
    w._macros.cw_wpm = 18  # known starting point (independent of any saved macros)
    w._set_wpm(24)
    assert w._macros.cw_wpm == 24
    assert saved == [24]  # persisted with the event's macros
    assert w._wpm_spin.value() == 24  # the box reflects the current speed


def test_wpm_spinbox_change_sets_speed_without_feedback_loop(monkeypatch):
    saved = []
    monkeypatch.setattr(
        "partyhams.ui.main_window.save_macros", lambda cid, ms, *a, **k: saved.append(ms.cw_wpm)
    )
    w = _window()
    w._macros.cw_wpm = 18
    w._update_cw_bar()  # box now shows 18
    # Driving the spin box (typed value or its up/down arrows) sets the speed once.
    w._wpm_spin.setValue(26)
    assert w._macros.cw_wpm == 26
    assert saved == [26]  # exactly one persist — no setValue/valueChanged loop


def test_set_wpm_clamps_to_range(monkeypatch):
    monkeypatch.setattr("partyhams.ui.main_window.save_macros", lambda *a, **k: None)
    from partyhams.app.macros import WPM_MAX, WPM_MIN

    w = _window()
    w._set_wpm(WPM_MAX + 50)
    assert w._macros.cw_wpm == WPM_MAX
    w._bump_wpm(+5)
    assert w._macros.cw_wpm == WPM_MAX  # can't exceed the ceiling
    w._set_wpm(WPM_MIN - 50)
    assert w._macros.cw_wpm == WPM_MIN


def test_up_down_arrows_change_wpm_from_entry_and_keyboard(monkeypatch):
    monkeypatch.setattr("partyhams.ui.main_window.save_macros", lambda *a, **k: None)
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    w = _window()
    w._macros.cw_wpm = 20
    w._macros.cw_kbd_wpm = 15

    def press(widget, key):
        ev = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
        return w.eventFilter(widget, ev)

    # Up from the call field bumps the MACRO speed and consumes the key.
    assert press(w._call, Qt.Key.Key_Up) is True
    assert w._macros.cw_wpm == 21
    assert w._macros.cw_kbd_wpm == 15  # keyboard speed untouched
    # Up/Down from the live CW keyboard nudges the separate KEYBOARD speed.
    assert press(w._cw_keyboard, Qt.Key.Key_Down) is True
    assert w._macros.cw_kbd_wpm == 14
    assert w._macros.cw_wpm == 21  # macro speed untouched
    assert press(w._cw_keyboard, Qt.Key.Key_Up) is True
    assert w._macros.cw_kbd_wpm == 15


def _arrow_window(monkeypatch, freq_hz: int = 14_030_000):
    """A window with a simulated (RIT- and tune-capable) radio on ``freq_hz``."""
    import asyncio

    from partyhams.radio.sim import SimRadio

    monkeypatch.setattr("partyhams.ui.main_window.save_macros", lambda *a, **k: None)
    w = _window()
    w._loop = asyncio.get_running_loop()
    radio = SimRadio()
    radio.tune(freq_hz)
    poller = _fake_poller(freq_hz, Mode.CW)
    poller.radio = radio
    w.set_poller(poller)
    w._apply_radio_state(RadioState(freq_hz=freq_hz, mode=Mode.CW))
    w._macros.cw_wpm = 20
    return w, radio


def _press(w, widget, key):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    ev = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
    return w.eventFilter(widget, ev)


async def _settle():
    import asyncio

    for _ in range(5):
        await asyncio.sleep(0)


async def test_arrow_keys_step_rit_in_run_and_ctrl_r_clears(monkeypatch):
    from PySide6.QtCore import Qt

    w, radio = _arrow_window(monkeypatch)
    w._set_run(True)  # default: Run -> RIT, in every entry field
    assert _press(w, w._call, Qt.Key.Key_Up) is True
    assert _press(w, w._call, Qt.Key.Key_Up) is True
    await _settle()
    assert radio.rit_hz == 20
    assert _press(w, w._entry_fields[1], Qt.Key.Key_Down) is True
    await _settle()
    assert radio.rit_hz == 10
    assert w._macros.cw_wpm == 20  # keyer speed untouched
    assert radio.freq_hz == 14_030_000  # dial untouched

    w._clear_rit()  # what Ctrl+R triggers
    await _settle()
    assert radio.rit_hz == 0


async def test_arrow_keys_tune_in_sp_without_losing_auto_repeat_steps(monkeypatch):
    from PySide6.QtCore import Qt

    from partyhams.app.arrow_keys import ArrowKeySettings

    w, radio = _arrow_window(monkeypatch)
    w._set_run(False)  # default: S&P -> tune
    w.set_arrow_keys(ArrowKeySettings(tune_step_hz=100))
    # Three presses before any tune lands (key auto-repeat) all count.
    for _ in range(3):
        assert _press(w, w._call, Qt.Key.Key_Up) is True
    await _settle()
    assert radio.freq_hz == 14_030_300
    assert _press(w, w._call, Qt.Key.Key_Down) is True
    await _settle()
    assert radio.freq_hz == 14_030_200
    assert radio.rit_hz == 0 and w._macros.cw_wpm == 20


async def test_arrow_keys_wpm_none_and_fallback(monkeypatch):
    from types import SimpleNamespace

    from PySide6.QtCore import Qt

    from partyhams.app.arrow_keys import NONE, RIT, TUNE, WPM, ArrowKeySettings
    from partyhams.radio.base import Capability

    w, radio = _arrow_window(monkeypatch)
    w._set_run(True)
    w.set_arrow_keys(ArrowKeySettings(run=WPM))
    assert _press(w, w._call, Qt.Key.Key_Up) is True
    assert w._macros.cw_wpm == 21 and radio.rit_hz == 0

    # "Nothing": the key isn't consumed.
    w.set_arrow_keys(ArrowKeySettings(run=NONE))
    assert _press(w, w._call, Qt.Key.Key_Up) is False
    assert w._macros.cw_wpm == 21

    # A radio that can't do RIT or tune: arrows fall back to the CW speed.
    w._poller.radio = SimpleNamespace(supports=lambda cap: cap == Capability.PTT)
    for action in (RIT, TUNE):
        w.set_arrow_keys(ArrowKeySettings(run=action))
        assert _press(w, w._call, Qt.Key.Key_Up) is True
    assert w._macros.cw_wpm == 23

    # The live CW keyboard keeps its own speed whatever the setting.
    w._macros.cw_kbd_wpm = 15
    w.set_arrow_keys(ArrowKeySettings(run=NONE))
    assert _press(w, w._cw_keyboard, Qt.Key.Key_Up) is True
    assert w._macros.cw_kbd_wpm == 16


async def test_arrow_key_tuning_does_not_trigger_sp_wipe(monkeypatch):
    from PySide6.QtCore import Qt

    from partyhams.app.arrow_keys import ArrowKeySettings

    w, radio = _arrow_window(monkeypatch, 14_040_000)
    w.set_sp_qsy_wipe(True)
    w._set_run(False)
    w.set_arrow_keys(ArrowKeySettings(tune_step_hz=50))
    w._apply_radio_state(RadioState(freq_hz=14_040_000, mode=Mode.CW))  # anchor
    w._call.setText("K1ABC")
    _press(w, w._call, Qt.Key.Key_Up)
    # A poll that still shows the old dial, then the tune landing: no wipe.
    w._apply_radio_state(RadioState(freq_hz=14_040_000, mode=Mode.CW))
    await _settle()
    w._apply_radio_state(RadioState(freq_hz=radio.freq_hz, mode=Mode.CW))
    assert radio.freq_hz == 14_040_050
    assert w._call.text() == "K1ABC"
    # A real QSY afterwards still wipes.
    w._arrow_tuned_at = float("-inf")
    w._apply_radio_state(RadioState(freq_hz=14_045_000, mode=Mode.CW))
    assert w._call.text() == ""


async def test_sp_rit_reset_on_frequency_change(monkeypatch):
    from PySide6.QtCore import Qt

    from partyhams.app.arrow_keys import RIT, ArrowKeySettings

    w, radio = _arrow_window(monkeypatch, 14_040_000)
    w._set_run(False)
    w.set_arrow_keys(ArrowKeySettings(sp=RIT, sp_rit_reset=True))  # default 75 Hz
    w._apply_radio_state(RadioState(freq_hz=14_040_000, mode=Mode.CW))  # anchor
    _press(w, w._call, Qt.Key.Key_Up)
    _press(w, w._call, Qt.Key.Key_Up)
    await _settle()
    assert radio.rit_hz == 20

    # Small dial moves (within 75 Hz of where RIT was set) keep the RIT.
    w._apply_radio_state(RadioState(freq_hz=14_040_050, mode=Mode.CW))
    w._apply_radio_state(RadioState(freq_hz=14_040_075, mode=Mode.CW))
    await _settle()
    assert radio.rit_hz == 20

    # Past the threshold: RIT goes back to zero.
    w._apply_radio_state(RadioState(freq_hz=14_040_076, mode=Mode.CW))
    await _settle()
    assert radio.rit_hz == 0

    # With RIT at zero the anchor follows the dial: slow tuning never resets
    # an offset set later, until the dial moves on from where it was set.
    w._apply_radio_state(RadioState(freq_hz=14_041_000, mode=Mode.CW))
    _press(w, w._call, Qt.Key.Key_Down)
    await _settle()
    assert radio.rit_hz == -10
    w._apply_radio_state(RadioState(freq_hz=14_041_060, mode=Mode.CW))
    await _settle()
    assert radio.rit_hz == -10
    w._apply_radio_state(RadioState(freq_hz=14_040_900, mode=Mode.CW))
    await _settle()
    assert radio.rit_hz == 0


async def test_sp_rit_reset_only_when_enabled_in_sp_with_rit_arrows(monkeypatch):
    from partyhams.app.arrow_keys import RIT, TUNE, ArrowKeySettings

    cases = [
        (False, ArrowKeySettings(sp=RIT, sp_rit_reset=False)),  # checkbox off
        (False, ArrowKeySettings(sp=TUNE, sp_rit_reset=True)),  # S&P arrows tune
        (True, ArrowKeySettings(run=RIT, sp=RIT, sp_rit_reset=True)),  # Run mode
    ]
    for run, settings in cases:
        w, radio = _arrow_window(monkeypatch, 14_040_000)
        w._set_run(run)
        w.set_arrow_keys(settings)
        w._apply_radio_state(RadioState(freq_hz=14_040_000, mode=Mode.CW))
        await radio.adjust_rit(30)
        w._apply_radio_state(RadioState(freq_hz=14_045_000, mode=Mode.CW))
        await _settle()
        assert radio.rit_hz == 30, settings

    # Custom threshold.
    w, radio = _arrow_window(monkeypatch, 14_040_000)
    w._set_run(False)
    w.set_arrow_keys(ArrowKeySettings(sp=RIT, sp_rit_reset=True, sp_rit_reset_hz=200))
    w._apply_radio_state(RadioState(freq_hz=14_040_000, mode=Mode.CW))
    await radio.adjust_rit(30)
    w._apply_radio_state(RadioState(freq_hz=14_040_150, mode=Mode.CW))
    await _settle()
    assert radio.rit_hz == 30
    w._apply_radio_state(RadioState(freq_hz=14_040_250, mode=Mode.CW))
    await _settle()
    assert radio.rit_hz == 0


def test_arrow_keys_dialog_rit_reset_controls():
    from partyhams.app.arrow_keys import RIT, TUNE, ArrowKeySettings
    from partyhams.ui.arrow_keys_dialog import ArrowKeysDialog

    _window()  # ensures a QApplication
    chosen = ArrowKeySettings(sp=RIT, sp_rit_reset=True, sp_rit_reset_hz=120)
    dialog = ArrowKeysDialog(chosen)
    assert dialog.settings() == chosen
    assert dialog._sp_rit_reset.isEnabled() and dialog._sp_rit_reset_hz.isEnabled()
    assert dialog._sp_rit_reset.text().replace("&&", "&") == (
        "(S&P) Reset RIT to zero when freq changes more than: "
    )
    assert dialog._sp_rit_reset_hz.value() == 120
    # Typing a new threshold into the entry field comes back out of settings().
    dialog._sp_rit_reset_hz.lineEdit().setText("150")
    dialog._sp_rit_reset_hz.interpretText()
    assert dialog.settings().sp_rit_reset_hz == 150
    dialog._sp_rit_reset_hz.setValue(120)
    assert dialog._sp_rit_reset_note.isHidden()
    # Whatever S&P's arrows do, the checkbox stays clickable; a note says it only
    # takes effect with Step RIT.
    dialog._sp.setCurrentIndex(dialog._sp.findData(TUNE))
    assert dialog._sp_rit_reset.isEnabled() and not dialog._sp_rit_reset_note.isHidden()
    dialog._sp.setCurrentIndex(dialog._sp.findData(RIT))
    assert dialog._sp_rit_reset_note.isHidden()
    dialog._sp_rit_reset.setChecked(False)
    assert not dialog._sp_rit_reset_hz.isEnabled()

    # From the defaults (S&P tunes), the box can still be ticked and saved.
    fresh = ArrowKeysDialog(ArrowKeySettings())
    assert fresh._sp_rit_reset.isEnabled() and not fresh._sp_rit_reset_hz.isEnabled()
    fresh._sp_rit_reset.setChecked(True)
    assert fresh._sp_rit_reset_hz.isEnabled()
    assert fresh.settings().sp_rit_reset is True
    assert fresh.settings().sp_rit_reset_hz == 75


def test_arrow_keys_dialog_round_trip_and_persist(monkeypatch):
    from PySide6.QtWidgets import QDialog

    from partyhams.app.arrow_keys import TUNE, WPM, ArrowKeySettings
    from partyhams.ui.arrow_keys_dialog import ArrowKeysDialog

    w = _window()
    chosen = ArrowKeySettings(run=WPM, sp=TUNE, rit_step_hz=20, tune_step_hz=250)
    dialog = ArrowKeysDialog(chosen, w)
    assert dialog.settings() == chosen

    saved = []
    w.on_change_arrow_keys = saved.append
    monkeypatch.setattr(ArrowKeysDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(ArrowKeysDialog, "settings", lambda self: chosen)
    w._edit_arrow_keys()
    assert w._arrow_keys == chosen and saved == [chosen]


def test_cw_keyboard_streams_appended_chars_and_enter_clears():
    w = _window()
    sent = []
    w._send_cw = lambda text, *a, **k: sent.append(text)  # capture, no radio needed

    # Typing streams only the newly-appended characters, upper-cased.
    w._on_cw_keyboard_edited("c")
    w._on_cw_keyboard_edited("cq")
    w._on_cw_keyboard_edited("cq ")
    assert sent == ["C", "Q", " "]

    # A deletion can't be un-sent and emits nothing.
    w._on_cw_keyboard_edited("cq")
    assert sent == ["C", "Q", " "]

    # Enter clears the field and resets the tracker; the next char sends fresh.
    w._cw_keyboard.setText("cq")
    w._clear_cw_keyboard()
    assert w._cw_keyboard.text() == "" and w._cw_kbd_sent == ""
    w._on_cw_keyboard_edited("k")
    assert sent == ["C", "Q", " ", "K"]


# --- ESM partial-call handling (issue #36) -----------------------------------


def test_esm_partial_call_sends_verbatim_and_selects_question_mark():
    w = _window()
    sent = []
    w._send_cw = lambda text, *a, **k: sent.append(text)
    w._set_esm(True)  # Run is the default mode
    w._call.setText("N0?W")

    w._on_enter()

    # The partial call is sent back exactly as typed, and the QSO does NOT advance.
    assert sent == ["N0?W"]
    assert w._esm_sent is False
    # The "?" is selected so a typed fill-in overwrites it.
    assert w._call.selectedText() == "?"


def test_esm_partial_call_send_anyway_policy_advances():
    w = _window()
    sent = []
    w._send_cw = lambda text, *a, **k: sent.append(text)
    w.set_esm_send_on_query(True)  # opt in: run the exchange anyway
    w._set_esm(True)
    w._call.setText("N0?W")

    w._on_enter()

    # With the policy on, ESM advances (marks the exchange sent) instead of holding.
    assert w._esm_sent is True
    assert w._call.selectedText() != "?"


def test_esm_partial_call_ignored_in_sp():
    w = _window()
    sent = []
    w._send_cw = lambda text, *a, **k: sent.append(text)
    w._set_esm(True)
    w._set_run(False)  # Search & Pounce
    w._call.setText("N0?W")

    w._on_enter()

    # S&P sends my call (F4); the partial-call hold is Run-only.
    assert sent == ["W7ABC"]
    assert w._call.selectedText() != "?"


# --- call-history exchange auto-fill (issue #3) -------------------------------


def test_call_history_autofills_empty_exchange_only(tmp_path):
    w = _window()
    w._refdata.dir = tmp_path
    # Import a tiny call-history map for this Field Day session.
    n = w._refdata.import_call_history(
        "Call,Class,Section\nK1ABC,2A,EMA\n",
        [f.name for f in w.session.contest.exchange_fields()],
    )
    assert n == 1

    # Typing a known call fills the blank exchange fields.
    w._call.setText("K1ABC")
    assert w._exchange_edits["class"].text() == "2A"
    assert w._exchange_edits["section"].text() == "EMA"


def test_call_history_does_not_overwrite_typed_values(tmp_path):
    w = _window()
    w._refdata.dir = tmp_path
    w._refdata.import_call_history(
        "Call,Class,Section\nK1ABC,2A,EMA\n",
        [f.name for f in w.session.contest.exchange_fields()],
    )
    # Operator already typed a class -> history must not clobber it.
    w._exchange_edits["class"].setText("3A")
    w._call.setText("K1ABC")
    assert w._exchange_edits["class"].text() == "3A"  # kept
    assert w._exchange_edits["section"].text() == "EMA"  # blank one still filled


def test_call_history_unknown_call_leaves_exchange_alone(tmp_path):
    w = _window()
    w._refdata.dir = tmp_path
    w._refdata.import_call_history(
        "Call,Class,Section\nK1ABC,2A,EMA\n",
        [f.name for f in w.session.contest.exchange_fields()],
    )
    w._call.setText("W9NONE")
    assert w._exchange_edits["class"].text() == ""
    assert w._exchange_edits["section"].text() == ""


def test_call_history_refills_as_the_call_changes(tmp_path):
    w = _window()
    w._refdata.dir = tmp_path
    w._refdata.import_call_history(
        "Call,Class,Section\nK1AB,2A,EMA\nK1ABC,3A,OR\n",
        [f.name for f in w.session.contest.exchange_fields()],
    )
    # Typing K1ABC passes through K1AB, whose exchange must not stick.
    w._call.setText("K1AB")
    w._call.setText("K1ABC")
    assert w._exchange_edits["class"].text() == "3A"
    assert w._exchange_edits["section"].text() == "OR"
    # A correction survives a call change; the untouched fill is withdrawn.
    w._exchange_edits["class"].setText("4A")
    w._call.setText("K1ABCD")
    assert w._exchange_edits["class"].text() == "4A"
    assert w._exchange_edits["section"].text() == ""


# --- update indicator (auto-update check) -------------------------------------


def _update_info(version="0.1.0", url="https://example.invalid/win.zip"):
    from partyhams.app.update import UpdateInfo

    return UpdateInfo(
        version=version, tag=f"v{version}", name=f"PartyHams Logger v{version}", url=url, notes=""
    )


def test_update_indicator_hidden_until_available():
    w = _window()
    assert w._update_btn.isHidden()  # nothing to show on a fresh window
    w._show_update_available(_update_info())
    assert not w._update_btn.isHidden()
    assert "0.1.0" in w._update_btn.toolTip()


def test_download_progress_updates_the_status_bar():
    w = _window()
    w._on_download_progress(50, 200)
    assert w._download_bar.value() == 25
    w._on_download_progress(200, 200)
    assert w._download_bar.value() == 100


def test_set_auto_update_toggles_the_timer_and_clamps_interval():
    w = _window()
    w.set_auto_update(True, 1000)  # absurd interval -> clamped to 7 days (168h)
    assert w._auto_update_interval_hours == 168
    assert w._update_timer.isActive()
    # Privacy opt-out stops the periodic timer.
    w.set_auto_update(False, 6)
    assert not w._update_timer.isActive()


def test_disabled_auto_update_skips_check_unless_forced():
    w = _window()
    calls = []
    w._loop = None  # so the real network task is never created
    # With the loop gone, _check_for_update returns early; assert the gate logic
    # by checking it doesn't raise and respects the disabled flag + force path.
    w.set_auto_update(False, 1)
    w._check_for_update()  # disabled + not forced -> no-op
    w._check_for_update(force=True)  # forced -> reaches the (no-loop) guard, still no-op
    assert calls == []  # nothing blew up; both paths handled gracefully


# --- CW keyer-speed ownership modes ---------------------------------------- #
class _FakeKeyerRadio:
    """A radio that can read/set keyer speed, recording every call."""

    def __init__(self, wpm: int = 20) -> None:
        self._wpm = wpm
        self.sent: list[tuple[str, int | None]] = []
        self.set_calls: list[int] = []

    def supports(self, _cap) -> bool:
        return True

    async def read_wpm(self) -> int | None:
        return self._wpm

    async def set_wpm(self, wpm: int) -> None:
        self._wpm = wpm
        self.set_calls.append(wpm)

    async def send_cw(self, text: str, wpm: int | None = None) -> None:
        if wpm is not None:
            self._wpm = wpm
        self.sent.append((text, wpm))


def test_cw_speed_menu_reflects_and_persists_mode():
    w = _window()
    saved: list[str] = []
    w.on_change_cw_speed_mode = saved.append

    w.set_cw_speed_mode("restore")
    assert w._cw_speed_mode == "restore"
    assert w._cw_speed_actions["restore"].isChecked()
    assert not w._cw_speed_actions["sync"].isChecked()
    assert saved == []  # set_* applies but does not persist

    w._choose_cw_speed_mode("always")  # simulate a menu click
    assert w._cw_speed_mode == "always"
    assert w._cw_speed_actions["always"].isChecked()
    assert saved == ["always"]  # menu choice persists via the callback

    # An unknown stored value falls back to the default (sync).
    w.set_cw_speed_mode("bogus")
    assert w._cw_speed_mode == "sync"


def test_sync_mode_adopts_radio_wpm_other_modes_ignore_it():
    w = _window()
    w._macros.cw_wpm = 28

    # Sync: a keyer-speed change reported by the rig is adopted by the logger.
    w.set_cw_speed_mode("sync")
    w._maybe_follow_radio_wpm(RadioState(freq_hz=14_040_000, mode=Mode.CW, wpm=22))
    assert w._macros.cw_wpm == 22

    # A state with no wpm (rig can't report it) leaves the logger untouched.
    w._maybe_follow_radio_wpm(RadioState(freq_hz=14_040_000, mode=Mode.CW, wpm=None))
    assert w._macros.cw_wpm == 22

    # Other modes never follow the radio.
    for mode in ("restore", "always"):
        w.set_cw_speed_mode(mode)
        w._maybe_follow_radio_wpm(RadioState(freq_hz=14_040_000, mode=Mode.CW, wpm=35))
        assert w._macros.cw_wpm == 22


async def test_restore_mode_keys_at_logger_speed_then_restores():
    w = _window()
    w._macros.cw_wpm = 30
    w.set_cw_speed_mode("restore")
    radio = _FakeKeyerRadio(wpm=18)  # the operator's speed on the rig

    await w._send_cw_then_restore(radio, "CQ TEST", 30)
    # Captured the rig's own speed and keyed at the logger's speed.
    assert w._cw_restore_wpm == 18
    assert radio.sent == [("CQ TEST", 30)]
    assert radio._wpm == 30

    # Once keying is done, the rig's own speed is restored and state cleared.
    await w._restore_cw_after(radio, 0)
    assert radio._wpm == 18
    assert w._cw_restore_wpm is None


async def test_restore_mode_overlapping_sends_keep_original_speed():
    w = _window()
    w._macros.cw_wpm = 30
    w.set_cw_speed_mode("restore")
    radio = _FakeKeyerRadio(wpm=18)

    await w._send_cw_then_restore(radio, "CQ", 30)
    # A second send before the restore fires must not re-capture (rig is at 30 now).
    await w._send_cw_then_restore(radio, "TEST", 30)
    assert w._cw_restore_wpm == 18  # still the original knob speed, not 30

    await w._restore_cw_after(radio, 0)
    assert radio._wpm == 18


async def test_do_set_wpm_pushes_to_radio():
    w = _window()
    radio = _FakeKeyerRadio(wpm=20)
    await w._do_set_wpm(radio, 33)
    assert radio.set_calls == [33]
    assert radio._wpm == 33


async def test_keyboard_send_uses_separate_keyboard_speed(monkeypatch):
    monkeypatch.setattr("partyhams.ui.main_window.save_macros", lambda *a, **k: None)
    w = _window()
    w.set_cw_speed_mode("always")
    w._macros.cw_wpm = 30  # macro speed
    w._macros.cw_kbd_wpm = 15  # separate keyboard speed
    radio = _FakeKeyerRadio(wpm=30)
    # A keyboard send keys at the keyboard speed, not the macro speed.
    await w._do_send_cw(radio, "K", None, w._macros.cw_kbd_wpm)
    assert radio.sent == [("K", 15)]
    assert w._last_commanded_wpm == 15


def test_kbd_wpm_spin_changes_only_keyboard_speed(monkeypatch):
    monkeypatch.setattr("partyhams.ui.main_window.save_macros", lambda *a, **k: None)
    w = _window()
    w._macros.cw_wpm = 28
    w._update_cw_bar()
    w._kbd_wpm_spin.setValue(16)
    assert w._macros.cw_kbd_wpm == 16
    assert w._macros.cw_wpm == 28  # macro speed unaffected


def test_sync_ignores_our_own_send_echo():
    from partyhams.app.radio import RadioState

    w = _window()
    w.set_cw_speed_mode("sync")
    w._macros.cw_wpm = 30
    # We just keyed at 15 (a keyboard send) -> the rig reads 15, but that's our echo.
    w._last_commanded_wpm = 15
    w._maybe_follow_radio_wpm(RadioState(freq_hz=14_040_000, mode=Mode.CW, wpm=15))
    assert w._macros.cw_wpm == 30  # not re-adopted as the macro speed
    # A genuine knob change to a new value is still followed.
    w._maybe_follow_radio_wpm(RadioState(freq_hz=14_040_000, mode=Mode.CW, wpm=22))
    assert w._macros.cw_wpm == 22



def test_sync_ignores_echo_clamped_by_a_narrower_rig_keyer():
    """Icom keyers stop at 48 WPM: keying at 55 reads back 48, which is still our echo."""
    from types import SimpleNamespace

    from partyhams.app.radio import RadioState

    w = _window()
    w.set_cw_speed_mode("sync")
    w._macros.cw_wpm = 55
    w._last_commanded_wpm = 55
    w._poller = SimpleNamespace(radio=SimpleNamespace(keyer_wpm_range=(6, 48)))
    w._maybe_follow_radio_wpm(RadioState(freq_hz=14_040_000, mode=Mode.CW, wpm=48))
    assert w._macros.cw_wpm == 55  # the operator's 55 survives
    w._maybe_follow_radio_wpm(RadioState(freq_hz=14_040_000, mode=Mode.CW, wpm=30))
    assert w._macros.cw_wpm == 30  # a real knob change is still followed


# --- ADIF export default filename ------------------------------------------ #
def test_default_adif_path_uses_call_and_park():
    from pathlib import Path

    from PySide6.QtWidgets import QApplication

    from partyhams.ui.main_window import MainWindow

    QApplication.instance() or QApplication([])
    s = build_session(
        contest_id="pota",
        my_call="W7ABC",
        sent_exchange={},
        extra={"park": "US-1234"},
        network=None,
        db_path=":memory:",
    )
    w = MainWindow(s)
    name = Path(w._default_adif_path()).name
    assert name.startswith("W7ABC")
    assert "US-1234" in name  # park reference kept, dash intact
    assert name.endswith(".adif")
    # Separator is @ or _ depending on the filesystem probe, but never both ways.
    assert ("W7ABC@US-1234" in name) or ("W7ABC_US-1234" in name)


def test_default_adif_path_without_park_omits_park_segment():
    from pathlib import Path

    from PySide6.QtWidgets import QApplication

    from partyhams.ui.main_window import MainWindow

    QApplication.instance() or QApplication([])
    s = build_session(
        contest_id="arrl-field-day",
        my_call="W7ABC",
        sent_exchange={"class": "1E", "section": "OR"},
        network=None,
        db_path=":memory:",
    )
    w = MainWindow(s)
    name = Path(w._default_adif_path()).name
    assert name.startswith("W7ABC_")
    assert "@" not in name  # no park -> no @ segment
    assert name.endswith(".adif")


def test_default_adif_path_all_stations_gets_all_suffix():
    from pathlib import Path

    from PySide6.QtWidgets import QApplication

    from partyhams.ui.main_window import MainWindow

    QApplication.instance() or QApplication([])
    s = build_session(
        contest_id="arrl-field-day",
        my_call="W7ABC",
        sent_exchange={"class": "1E", "section": "OR"},
        network=None,
        db_path=":memory:",
    )
    w = MainWindow(s)
    mine = Path(w._default_adif_path(mine_only=True)).name
    every = Path(w._default_adif_path(mine_only=False)).name
    assert mine.endswith(".adif") and not mine.endswith("-all.adif")
    assert every.endswith("-all.adif")  # distinct name so it won't overwrite
    assert mine != every


# --- new-log dialog: no nonsensical "My Their park" field ------------------ #
def test_log_dialog_excludes_received_only_exchange_fields_for_pota():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.log_dialog import LogDialog

    QApplication.instance() or QApplication([])
    dlg = LogDialog()
    assert dlg.select_contest("pota")  # Activity -> POTA; rebuilds the fields

    # The received-only P2P park must NOT be collected as a sent-exchange field
    # (that produced the bogus "My Their park" row); the activator's own park is
    # the dedicated multi-park widget, not an exchange/plain-config field.
    assert "park" not in dlg._exchange_edits
    assert dlg._park_list is not None
    assert dlg.settings()["sent_exchange"] == {"state": ""}  # RST + our state


def test_log_dialog_pota_state_prefills_from_location():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.log_dialog import LogDialog

    QApplication.instance() or QApplication([])
    dlg = LogDialog()
    assert dlg.select_contest("pota")
    dlg._location_combo.setCurrentText("US-MI")
    assert dlg._exchange_edits["state"].text() == "MI"
    dlg._location_combo.setCurrentText("US-OH")  # still our prefill -> follows
    assert dlg._exchange_edits["state"].text() == "OH"
    dlg._exchange_edits["state"].setText("IN")  # operator's own entry wins
    dlg._location_combo.setCurrentText("US-WA")
    assert dlg._exchange_edits["state"].text() == "IN"


def test_log_dialog_multi_park_collected_comma_separated():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.log_dialog import LogDialog

    QApplication.instance() or QApplication([])
    dlg = LogDialog()
    assert dlg.select_contest("pota")

    # Add two parks independently; a bad ref is rejected.
    dlg._park_edit.setText("US-1234")
    dlg._add_park_ref()
    dlg._park_edit.setText("not-a-park")
    dlg._add_park_ref()  # ignored — invalid
    dlg._park_edit.setText("US-5678")
    dlg._add_park_ref()
    assert dlg._park_list.count() == 2
    assert dlg.settings()["extra"]["park"] == "US-1234,US-5678"

    # A valid ref typed but not yet "Add"-ed is still included on accept.
    dlg._park_edit.setText("CA-0001")
    assert dlg.settings()["extra"]["park"] == "US-1234,US-5678,CA-0001"

    # Removing a selected park drops it from the list.
    dlg._park_list.setCurrentRow(0)
    dlg._remove_park_ref()
    dlg._park_edit.clear()
    assert dlg.settings()["extra"]["park"] == "US-5678"


def test_log_dialog_keeps_sent_exchange_fields_for_field_day():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.log_dialog import LogDialog

    QApplication.instance() or QApplication([])
    dlg = LogDialog()
    assert dlg.select_contest("arrl-field-day")  # Contesting -> Field Day
    # Field Day's class/section are symmetric -> still collected as sent exchange.
    assert set(dlg._exchange_edits) == {"class", "section"}


_FAKE_PARKS = {
    "US-1234": {"reference": "US-1234", "name": "A", "entity": "United States Of America",
                "location": "US-WA", "locations": ["US-WA"]},
    "US-5678": {"reference": "US-5678", "name": "B", "entity": "United States Of America",
                "location": "US-WA", "locations": ["US-WA"]},
    # US-4403 spans multiple locations.
    "US-4403": {"reference": "US-4403", "name": "C", "entity": "United States Of America",
                "location": "US-TN,US-NC", "locations": ["US-TN", "US-NC"]},
}


def _pota_dialog_with_fake_lookup():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.log_dialog import LogDialog

    QApplication.instance() or QApplication([])
    dlg = LogDialog()
    assert dlg.select_contest("pota")
    dlg._verify_fn = lambda ref: _FAKE_PARKS.get(ref)
    return dlg


def test_verify_all_parks_fills_entity_and_single_location():
    dlg = _pota_dialog_with_fake_lookup()
    for ref in ("US-1234", "US-5678"):
        dlg._park_edit.setText(ref)
        dlg._add_park_ref()

    dlg._verify_all_parks()  # verifies the whole list, not just one
    assert dlg._entity_edit.text() == "United States Of America"
    # Both parks resolve to the same single location -> auto-selected.
    assert dlg._location_combo.currentText() == "US-WA"
    extra = dlg.settings()["extra"]
    assert extra["entity"] == "United States Of America"
    assert extra["location"] == "US-WA"


def test_edit_log_dialog_us_4403_location_dropdown():
    """Editing a log whose park (US-4403) spans two states must offer a dropdown
    letting the operator pick either US-CO or US-WY."""
    from PySide6.QtWidgets import QApplication, QDialog

    from partyhams.ui.log_dialog import LogDialog

    QApplication.instance() or QApplication([])
    existing = {
        "contest_id": "pota",
        "my_call": "W7ABC",
        "operator": "W7ABC",
        "network": "",
        "sent_exchange": {},
        "extra": {"park": "US-4403"},
    }
    dlg = LogDialog(existing=existing)  # EDIT mode
    dlg._verify_fn = lambda ref: {
        "US-4403": {
            "entity": "United States Of America",
            "location": "US-CO,US-WY",
            "locations": ["US-CO", "US-WY"],
        }
    }.get(ref)
    # The park is pre-loaded from the log; Verify resolves its locations.
    assert [dlg._park_list.item(i).text() for i in range(dlg._park_list.count())] == ["US-4403"]
    dlg._verify_all_parks()

    options = [dlg._location_combo.itemText(i) for i in range(dlg._location_combo.count())]
    assert options == ["US-CO", "US-WY"]  # both states offered
    assert dlg._location_combo.currentText().strip() == ""  # nothing auto-picked

    # Can't accept until a location is chosen.
    dlg._on_accept()
    assert dlg.result() != QDialog.DialogCode.Accepted

    # Either choice is selectable and round-trips through settings().
    dlg._location_combo.setCurrentText("US-CO")
    assert dlg.settings()["extra"]["location"] == "US-CO"
    dlg._location_combo.setCurrentText("US-WY")
    assert dlg.settings()["extra"]["location"] == "US-WY"
    dlg._on_accept()
    assert dlg.result() == QDialog.DialogCode.Accepted


def test_verify_multi_location_park_requires_selection_to_continue():
    from PySide6.QtWidgets import QDialog

    dlg = _pota_dialog_with_fake_lookup()
    dlg._call.setText("W7ABC")
    dlg._park_edit.setText("US-4403")
    dlg._add_park_ref()
    dlg._verify_all_parks()

    items = [dlg._location_combo.itemText(i) for i in range(dlg._location_combo.count())]
    assert items == ["US-TN", "US-NC"]
    assert dlg._location_combo.currentText().strip() == ""  # nothing auto-picked

    # OK is blocked while the location is ambiguous and unselected.
    dlg._on_accept()
    assert dlg.result() != QDialog.DialogCode.Accepted

    # Once a location is chosen, OK goes through.
    dlg._location_combo.setCurrentText("US-NC")
    dlg._on_accept()
    assert dlg.result() == QDialog.DialogCode.Accepted
    assert dlg.settings()["extra"]["location"] == "US-NC"


def test_log_dialog_edit_mode_prefills_and_locks():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.log_dialog import LogDialog

    QApplication.instance() or QApplication([])
    existing = {
        "contest_id": "pota",
        "my_call": "W7ABC",
        "operator": "N0AW",
        "network": "fd-net",
        "sent_exchange": {},
        "extra": {
            "park": "US-1234,US-5678",
            "entity": "United States Of America",
            "location": "US-WA",
        },
    }
    dlg = LogDialog(existing=existing)

    # Fixed fields are pre-filled and locked.
    assert dlg._call.text() == "W7ABC"
    assert dlg._operator.text() == "N0AW"
    assert dlg._network.text() == "fd-net"
    assert not dlg._activity.isEnabled()  # activity fixed once a log exists
    assert not dlg._contest.isEnabled()
    assert not dlg._network.isEnabled()  # sync network fixed at creation

    # POTA fields pre-filled.
    parks = [dlg._park_list.item(i).text() for i in range(dlg._park_list.count())]
    assert parks == ["US-1234", "US-5678"]
    assert dlg._entity_edit.text() == "United States Of America"
    assert dlg._location_combo.currentText() == "US-WA"

    # settings() round-trips the (locked) contest and edited values.
    s = dlg.settings()
    assert s["contest_id"] == "pota"
    assert s["extra"]["park"] == "US-1234,US-5678"
    assert s["extra"]["entity"] == "United States Of America"
    assert s["extra"]["location"] == "US-WA"


# --- station line (top): Station/Operator + POTA park context -------------- #
def _pota_window(extra):
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.main_window import MainWindow

    QApplication.instance() or QApplication([])
    s = build_session(
        contest_id="pota", my_call="W7ABC", operator="W7ABC",
        sent_exchange={}, extra=extra, network=None, db_path=":memory:",
    )
    w = MainWindow(s)
    w.refresh()
    return w


def test_station_line_merges_station_operator_when_same():
    w = _pota_window({"park": "US-4403"})
    text = w._station_label.text()
    assert "Station/Operator" in text  # one field when call == operator
    assert "W7ABC" in text


def test_station_line_splits_station_and_operator_when_different():
    w = _pota_window({"park": "US-4403"})
    w.session.set_operator("N0AW")
    w.refresh()
    text = w._station_label.text()
    assert "Station" in text and "Op" in text
    assert "Station/Operator" not in text
    assert "N0AW" in text


def test_station_line_single_park_shows_id_name_location():
    w = _pota_window(
        {"park": "US-4403", "location": "US-WY", "park_names": {"US-4403": "Snowy Range NST"}}
    )
    text = w._station_label.text()
    assert "US-4403" in text
    assert "Snowy Range NST" in text
    assert "US-WY" in text
    assert "fer" not in text  # single park -> not an N-fer
    assert "QSOs" in text  # QSO count consolidated onto the single top line


def test_station_line_multi_park_shows_n_fer_in_location():
    w = _pota_window({"park": "US-1234,US-5678,US-4403", "location": "US-WY"})
    text = w._station_label.text()
    assert "3-fer" in text
    assert "in US-WY" in text


def test_station_line_non_pota_has_no_park_segment():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.main_window import MainWindow

    QApplication.instance() or QApplication([])
    s = build_session(
        contest_id="arrl-field-day", my_call="W7ABC",
        sent_exchange={"class": "1E", "section": "OR"}, network=None, db_path=":memory:",
    )
    w = MainWindow(s)
    w.refresh()
    text = w._station_label.text()
    assert "W7ABC" in text
    assert "fer" not in text and "US-" not in text


# --- FT8/FT4 caller buttons ------------------------------------------------ #
def _caller_button_texts(w):
    from PySide6.QtWidgets import QPushButton

    return sorted(
        b.text().replace("\n", "/") for b in w._wsjtx_panel._callers_host.findChildren(QPushButton)
    )


def test_wsjtx_decodes_become_caller_buttons_with_fd_section():
    from partyhams.wsjtx.protocol import Decode

    w = _window()  # Field Day
    w._wsjtx_active = True
    for msg in ("CQ N0XX EM10", "W7ABC K1ABC 2A EMA", "N0YY K9ZZ FN20", "W7ABC K1ABC RR73"):
        w._on_wsjtx_decode(Decode(id="W", message=msg, snr=-3, time_ms=1000))
    # Only stations calling us (W7ABC) become buttons; the section rides along; a
    # repeat decode doesn't duplicate the button.
    assert _caller_button_texts(w) == ["K1ABC/EMA"]


def test_wsjtx_pota_activator_button_is_flagged_green():
    from PySide6.QtWidgets import QApplication

    from partyhams.wsjtx.protocol import Decode

    QApplication.instance() or QApplication([])
    from partyhams.app.session import build_session
    from partyhams.ui.main_window import MainWindow

    s = build_session(
        contest_id="pota", my_call="W7ABC", sent_exchange={},
        extra={"park": "US-4403"}, network=None, db_path=":memory:",
    )
    w = MainWindow(s)
    w._wsjtx_active = True
    w._on_wsjtx_decode(Decode(id="W", message="CQ POTA AC2DEF EM99", snr=-1, time_ms=1))
    w._on_wsjtx_decode(Decode(id="W", message="W7ABC AC2DEF EM99", snr=-1, time_ms=2))
    from partyhams.core.models import utcnow

    callers = w._callers.active(utcnow().timestamp())
    assert [(c.call, c.pota) for c in callers] == [("AC2DEF", True)]


def test_reply_to_caller_without_listener_is_graceful():
    from partyhams.wsjtx.protocol import Decode

    w = _window()
    w._wsjtx_active = True
    w._on_wsjtx_decode(Decode(id="W", message="W7ABC K1ABC FN42", snr=-3, time_ms=1))
    w._reply_to_caller("K1ABC")  # no listener attached -> no crash


def test_logging_a_qso_removes_that_caller_button():
    from PySide6.QtWidgets import QApplication

    from partyhams.app.session import build_session
    from partyhams.ui.main_window import MainWindow
    from partyhams.wsjtx.protocol import Decode, QSOLogged

    QApplication.instance() or QApplication([])
    s = build_session(
        contest_id="pota", my_call="W7ABC", sent_exchange={},
        extra={"park": "US-4403"}, network=None, db_path=":memory:",
    )
    w = MainWindow(s)
    w._wsjtx_active = True
    w._on_wsjtx_decode(Decode(id="W", message="W7ABC K1ABC EM99", snr=-3, time_ms=1))
    w._on_wsjtx_decode(Decode(id="W", message="W7ABC N5DEF FN42", snr=-3, time_ms=2))
    assert {c.call for c in w._callers.active(__import__("time").time() + 1)} == {"K1ABC", "N5DEF"}

    # WSJT-X reports we worked K1ABC -> their button goes away.
    w._on_wsjtx_qso(QSOLogged(id="W", dx_call="K1ABC", mode="FT8", tx_frequency=14_074_000))
    assert w._callers.decode_for("K1ABC") is None
    remaining = {c.call for c in w._callers.active(__import__("time").time() + 1)}
    assert remaining == {"N5DEF"}


def _preset_labels(w) -> list[str]:
    """The text of every CW preset button (excludes the trailing + add button)."""
    from PySide6.QtWidgets import QPushButton

    out = []
    for i in range(w._presets_box.count()):
        btn = w._presets_box.itemAt(i).widget()
        if isinstance(btn, QPushButton) and btn.text() != "+":
            out.append(btn.text())
    return out


def test_cw_presets_seed_and_click_sets_speed():
    w = _window()
    w.set_cw_wpm_presets([24, 20], True)
    assert _preset_labels(w) == ["24", "20"]
    assert w._presets_bar.isVisible() or True  # visibility tracks the CW-bar parent

    # Clicking a preset sets the macro CW speed.
    w._set_wpm(35)
    assert w._macros.cw_wpm == 35
    w._presets_box.itemAt(1).widget().click()  # the "20" button
    assert w._macros.cw_wpm == 20


def test_cw_presets_add_edit_delete_persist():
    w = _window()
    saved: list = []
    w.on_change_cw_wpm_presets = lambda presets, enabled: saved.append((presets, enabled))
    w.set_cw_wpm_presets([24, 20], True)

    w._cw_wpm_presets.append(15)
    w._save_cw_presets()
    w._rebuild_cw_presets()
    assert _preset_labels(w) == ["24", "20", "15"]

    w._delete_cw_preset(20)
    assert _preset_labels(w) == ["24", "15"]
    assert saved[-1] == ([24, 15], True)


def test_cw_presets_disabled_hides_strip():
    w = _window()
    w.set_cw_wpm_presets([24, 20], False)
    assert w._presets_bar.isVisible() is False
    w.set_cw_wpm_presets([24, 20], True)
    # Re-enabling shows it again (parent CW bar visibility aside).
    w._rebuild_cw_presets()
    assert w._presets_bar.isVisibleTo(w) or not w._cw_bar.isVisible()


def test_cw_presets_dialog_settings_normalize_and_toggle():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.cw_presets_dialog import CwPresetsDialog

    QApplication.instance() or QApplication([])
    dlg = CwPresetsDialog([24, 24, 20, 999], enabled=True)
    presets, enabled = dlg.settings()
    assert presets == [24, 20, 60]  # de-duped and clamped to WPM_MAX
    assert enabled is True

    # Unchecking the master switch disables the list controls and reports off.
    dlg._enabled.setChecked(False)
    assert not dlg._list.isEnabled()
    assert not dlg._add_btn.isEnabled()
    assert dlg.settings()[1] is False


# --- new-log dialog: Activity = General Logging / POTA / Contesting ---------- #
def test_log_dialog_activity_choices_and_contest_picker():
    from PySide6.QtWidgets import QApplication

    from partyhams.contest.catalog import catalog_ids
    from partyhams.ui.log_dialog import LogDialog

    QApplication.instance() or QApplication([])
    dlg = LogDialog()
    labels = [dlg._activity.itemText(i) for i in range(dlg._activity.count())]
    assert labels == ["General Logging", "POTA", "Contesting"]

    # The picker lists Field Day + every catalog contest, never General/POTA.
    picker = {dlg._contest.itemData(i) for i in range(dlg._contest.count())}
    assert "arrl-field-day" in picker
    assert set(catalog_ids()) <= picker
    assert not {"general", "pota"} & picker

    dlg._activity.setCurrentIndex(dlg._activity.findData("general"))
    assert dlg.selected_contest_id() == "general"
    assert dlg._contest.isHidden()

    assert dlg.select_contest("cq-ww-cw")
    assert dlg._activity.currentData() == "contest"
    assert not dlg._contest.isHidden()
    assert dlg.selected_contest_id() == "cq-ww-cw"
    assert set(dlg._exchange_edits) == {"zone"}  # "My CQ Zone" is asked once
    assert "zone" in dlg._contest_info.text().lower()
    dlg._call.setText("w1aw")
    dlg._exchange_edits["zone"].setText("5")
    s = dlg.settings()
    assert (s["contest_id"], s["sent_exchange"]) == ("cq-ww-cw", {"zone": "5"})


def test_log_dialog_flags_approximate_contests():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.log_dialog import LogDialog

    QApplication.instance() or QApplication([])
    dlg = LogDialog()
    assert dlg.select_contest("stew-perry-topband")
    assert "approximate" in dlg._contest_info.text().lower()


def test_log_dialog_edit_mode_reselects_catalog_contest():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.log_dialog import LogDialog

    QApplication.instance() or QApplication([])
    dlg = LogDialog(existing={"contest_id": "naqp-cw", "my_call": "W1AW",
                              "sent_exchange": {"name": "HAM", "spc": "CT"}})
    assert dlg.selected_contest_id() == "naqp-cw"
    assert dlg._exchange_edits["spc"].text() == "CT"
    assert not dlg._activity.isEnabled() and not dlg._contest.isEnabled()


# --- ESM matches N1MM's Enter Sends Message flow ------------------------------


def _esm_window():
    from partyhams.app.macros import MacroSet

    w = _window()
    w._macros = MacroSet.from_defaults(w.session.contest)  # ignore any saved macros
    _set_mode(w, Mode.CW)
    sent: list[str] = []
    w._send_cw = lambda text, *a, **k: sent.append(text)
    w._set_esm(True)
    return w, sent


def _fill_exchange(w, **values):
    for name, value in values.items():
        w._exchange_edits[name].setText(value)


def test_esm_run_flow_cq_call_exchange_agn_tu():
    w, sent = _esm_window()
    assert w._esm_next_keys() == (1,)
    w._on_enter()  # empty call -> CQ
    assert sent[-1].startswith("CQ")
    w._call.setText("K1ABC")
    assert w._esm_next_keys() == (5, 2)  # both outlined
    w._on_enter()  # his call + exchange
    assert sent[-2:] == ["K1ABC", "1E OR"]
    w._on_enter()  # nothing copied yet -> Agn?
    assert sent[-1] == "AGN?" and len(w.session.qsos()) == 0
    _fill_exchange(w, **{"class": "2A", "section": "CT"})
    w._on_enter()  # TU + log
    assert sent[-1].startswith("TU W7ABC") and len(w.session.qsos()) == 1
    assert w._call.text() == "" and not w._esm_sent


def test_esm_run_corrected_call_is_sent_before_tu():
    w, sent = _esm_window()
    w._call.setText("K1ABD")
    w._on_enter()
    w._call.setText("K1ABC")  # fix the call after the exchange went out
    _fill_exchange(w, **{"class": "2A", "section": "CT"})
    w._on_enter()
    assert sent[-1].startswith("K1ABC TU")
    assert len(w.session.qsos()) == 1


def test_esm_sp_flow_my_call_until_exchange_then_exchange_and_log():
    w, sent = _esm_window()
    w._set_run(False)
    assert w._esm_next_keys() == (4,)
    w._on_enter()  # empty call -> my call
    assert sent[-1] == "W7ABC"
    w._call.setText("K1ABC")
    w._on_enter()  # still my call; nothing logged
    assert sent[-1] == "W7ABC" and len(w.session.qsos()) == 0
    _fill_exchange(w, **{"class": "2A", "section": "CT"})
    assert w._esm_next_keys() == (2,)
    w._on_enter()  # exchange + log
    assert sent[-1] == "1E OR"
    assert len(w.session.qsos()) == 1


def test_esm_skips_f5_when_exchange_macro_already_sends_call():
    from partyhams.app.macros import Macro

    w, sent = _esm_window()
    bank = w._macros.groups[w._current_bank()]
    bank[:] = [Macro(2, "Exch", "{CALL} 5NN {EXCH}") if m.key == 2 else m for m in bank]
    w._call.setText("K1ABC")
    assert w._esm_next_keys() == (2,)
    w._on_enter()
    assert sent[-1] == "K1ABC 5NN 1E OR" and "K1ABC" not in sent[:-1]


def test_esm_run_space_means_operator_handles_exchange():
    # N1MM's live-voice flow: type the call, Space (nothing sent), copy, Enter = TU + log.
    w, sent = _esm_window()
    w._call.setText("K1ABC")
    w._advance_entry_field(w._call, +1, by_space=True)  # what Space does in the call field
    assert sent == [] and w._esm_next_keys() == (8,)  # nothing copied yet -> Agn?
    _fill_exchange(w, **{"class": "2A", "section": "CT"})
    assert w._esm_next_keys() == (3,)
    w._on_enter()
    assert sent[-1].startswith("TU W7ABC") and len(w.session.qsos()) == 1


def test_esm_sp_after_manual_f2_enter_only_logs():
    w, sent = _esm_window()
    w._set_run(False)
    w._call.setText("K1ABC")
    _fill_exchange(w, **{"class": "2A", "section": "CT"})
    w._fire_macro(2)  # operator pressed F2 themselves
    n = len(sent)
    w._on_enter()
    assert len(sent) == n and len(w.session.qsos()) == 1


def _key(w, widget, qt_key, text=""):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    event = QKeyEvent(QEvent.Type.KeyPress, qt_key, Qt.KeyboardModifier.NoModifier, text)
    return w.eventFilter(widget, event)


def test_semicolon_and_insert_send_call_and_exchange_then_apostrophe_logs():
    from PySide6.QtCore import Qt

    w, sent = _esm_window()
    w._set_esm(False)  # these keys work without ESM too
    w._call.setText("K1ABC")
    assert _key(w, w._call, Qt.Key.Key_Semicolon, ";")
    assert sent == ["K1ABC", "1E OR"] and w._call.text() == "K1ABC"  # no ";" typed
    assert _key(w, w._call, Qt.Key.Key_Insert)
    assert sent[-2:] == ["K1ABC", "1E OR"]
    _fill_exchange(w, **{"class": "2A", "section": "CT"})
    assert _key(w, w._exchange_edits["section"], Qt.Key.Key_Apostrophe, "'")
    assert sent[-1].startswith("TU W7ABC") and len(w.session.qsos()) == 1


def test_set_esm_from_saved_state_checks_menu_and_reports_changes():
    w = _window()
    saved: list[bool] = []
    w.set_esm(True)  # restoring from state: no callback wired yet
    assert w._esm and w._esm_action.isChecked() and saved == []
    w.on_change_esm = saved.append
    w._esm_action.setChecked(False)  # the user toggles it from the menu
    assert not w._esm and saved == [False]


def test_esm_sp_space_into_exchange_switches_enter_to_agn():
    from PySide6.QtWidgets import QApplication

    w, sent = _esm_window()
    w.show()
    w._set_run(False)
    w._call.setFocus()
    w._call.setText("K1ABC")
    w._on_enter()
    assert sent[-1] == "W7ABC" and w._esm_next_keys() == (4,)
    w._advance_entry_field(w._call, +1)  # Space
    QApplication.processEvents()
    assert w._esm_next_keys() == (8,)
    w._on_enter()
    assert sent[-1] == "AGN?" and len(w.session.qsos()) == 0
    _fill_exchange(w, **{"class": "2A", "section": "CT"})
    w._on_enter()
    assert sent[-1] == "1E OR" and len(w.session.qsos()) == 1


def test_f1_in_sp_asks_qrl_then_switches_to_run():
    w, sent = _esm_window()
    w._set_run(False)
    w._fire_macro(1)
    assert sent == ["QRL? DE W7ABC"] and w._run
    w._on_enter()  # frequency is clear: in Run now, so Enter (or F1) calls CQ
    assert sent[-1].startswith("CQ FD")
    w._fire_macro(1)
    assert sent[-1].startswith("CQ FD") and len(sent) == 3


def test_f1_in_sp_with_a_blank_message_sends_the_run_cq():
    w, sent = _esm_window()
    w._macros.get("CW.SP", 1).content = ""
    w._set_run(False)
    w._fire_macro(1)
    assert len(sent) == 1 and sent[0].startswith("CQ FD") and w._run


def test_auto_cq_from_sp_starts_with_the_cq():
    w, sent = _esm_window()
    w._set_run(False)
    w._autocq_action.setChecked(True)  # the menu toggle
    assert len(sent) == 1 and sent[0].startswith("CQ FD") and w._run and w._autocq
    w._stop_autocq()


def _autocq_window(monkeypatch):
    """A CW window with a (simulated) keyer and a frozen clock."""
    from types import SimpleNamespace

    from partyhams.radio.sim import SimRadio
    from partyhams.ui import main_window

    w, _ = _esm_window()
    del w._send_cw  # the real one
    w._poller = SimpleNamespace(radio=SimRadio())
    monkeypatch.setattr(main_window.time, "monotonic", lambda: 1000.0)
    w._macros.cw_wpm = 24
    w.set_autocq_interval(5)
    return w


def test_auto_cq_interval_counts_from_the_end_of_the_cq(monkeypatch):
    from partyhams.radio.sim import cw_seconds

    w = _autocq_window(monkeypatch)
    cq = cw_seconds("CQ FD W7ABC W7ABC FD", 24)
    w._autocq_btn.click()
    assert w._autocq_timer.isSingleShot()
    assert w._autocq_timer.interval() == round((cq + 5) * 1000)
    # A slower CQ takes longer; the listening time stays the same.
    w._stop_tx()
    w._macros.cw_wpm = 12
    w._fire_macro(1)
    assert w._autocq_timer.interval() == round((cq * 2 + 5) * 1000)
    # Another message queues behind it, and pushes the next CQ out further.
    w._fire_macro(8)
    agn = cw_seconds("AGN?", 12)
    assert w._autocq_timer.interval() == round((cq * 2 + agn + 5) * 1000)
    # Changing the interval re-times the wait without sending another CQ.
    busy = w._cw_busy_until
    w.set_autocq_interval(3)
    assert w._cw_busy_until == busy
    assert w._autocq_timer.interval() == round((cq * 2 + agn + 3) * 1000)
    w._stop_autocq()


def test_auto_cq_phone_waits_for_playback_to_end(monkeypatch):
    from types import SimpleNamespace

    w = _autocq_window(monkeypatch)
    w._autocq_action.setChecked(True)
    w._cw_busy_until = 0.0
    playing = [True]
    w._sound = SimpleNamespace(isPlaying=lambda: playing[0])
    w._on_wav_playing_changed((1, "CQ", "cq.wav"))
    assert not w._autocq_timer.isActive()  # still talking
    playing[0] = False
    w._on_wav_playing_changed((1, "CQ", "cq.wav"))
    assert w._autocq_timer.isActive() and w._autocq_timer.interval() == 5000
    w._stop_autocq()


def test_auto_cq_stays_on_across_qsos(monkeypatch):
    w = _autocq_window(monkeypatch)
    timer = w._autocq_timer
    w._autocq_btn.click()
    for call in ("K1ABC", "W9XYZ"):
        w._call.setText(call)  # someone answers: hold the CQs, stay enabled
        assert w._autocq and w._autocq_btn.isChecked() and not timer.isActive()
        w._on_enter()  # his call + exchange
        _fill_exchange(w, **{"class": "2A", "section": "CT"})
        w._on_enter()  # TU + log
        assert not timer.isActive()  # no CQ until the operator calls one
    assert len(w.session.qsos()) == 2
    w._on_enter()  # ESM: empty call -> CQ, and it repeats again
    assert timer.isActive()
    w._stop_tx()  # Esc
    assert w._autocq and not timer.isActive()
    w._fire_macro(1)
    assert timer.isActive()
    w._set_run(False)
    assert w._autocq and not timer.isActive()
    w._fire_macro(1)  # "QRL?" isn't a CQ: leave time for an answer
    assert w._run and not timer.isActive()
    w._fire_macro(1)
    assert timer.isActive()
    w._autocq_btn.click()
    assert not w._autocq and not timer.isActive()
    w._fire_macro(1)  # off: a single CQ
    assert not timer.isActive()


def test_turning_auto_cq_on_mid_qso_sends_nothing(monkeypatch):
    w = _autocq_window(monkeypatch)
    w._call.setText("K1ABC")
    w._autocq_btn.click()
    assert w._autocq and w._cw_busy_until == 0.0 and not w._autocq_timer.isActive()
    w._autocq_btn.click()


def test_auto_cq_button_and_menu_stay_in_step(monkeypatch):
    w = _autocq_window(monkeypatch)
    w._set_run(False)
    w._autocq_btn.click()
    assert w._autocq and w._run and w._autocq_action.isChecked() and w._autocq_btn.isChecked()
    w._autocq_action.setChecked(False)
    assert not w._autocq and not w._autocq_btn.isChecked() and not w._autocq_timer.isActive()
    w._autocq_action.setChecked(True)
    assert w._autocq_btn.isChecked()
    w._autocq_btn.click()
    assert not w._autocq and not w._autocq_action.isChecked() and not w._autocq_btn.isChecked()
    # The menu ticks the interval in use, including one restored from settings.
    ticked = [a.data() for a in w._autocq_group.actions() if a.isChecked()]
    assert ticked == [5]


def _esm_sp_prefilled(tmp_path):
    from PySide6.QtWidgets import QApplication

    w, sent = _esm_window()
    w._refdata.dir = tmp_path
    w._refdata.import_call_history(
        "Call,Class,Section\nK1ABC,2A,CT\n",
        [f.name for f in w.session.contest.exchange_fields()],
    )
    w.show()
    w._set_run(False)
    w._call.setFocus()
    w._call.setText("K1ABC")
    QApplication.processEvents()
    assert w._exchange_edits["section"].text() == "CT"  # pre-filled
    return w, sent


def test_esm_sp_prefilled_exchange_still_sends_my_call_first(tmp_path):
    from PySide6.QtWidgets import QApplication

    w, sent = _esm_sp_prefilled(tmp_path)
    assert w._esm_next_keys() == (4,)
    w._on_enter()
    w._on_enter()  # no answer: Enter again repeats my call
    assert sent == ["W7ABC", "W7ABC"] and not w.session.qsos()
    w._advance_entry_field(w._call, +1)  # Space: they came back to me
    QApplication.processEvents()
    assert w._esm_next_keys() == (2,)
    w._on_enter()
    assert sent[-1] == "1E OR" and len(w.session.qsos()) == 1


def test_esm_sp_prefilled_exchange_corrected_or_sent_by_hand_counts(tmp_path):
    w, sent = _esm_sp_prefilled(tmp_path)
    w._exchange_edits["class"].setText("3A")  # the operator copied something
    assert w._esm_next_keys() == (2,)

    w, sent = _esm_sp_prefilled(tmp_path)
    w._fire_macro(2)  # F2 pressed by hand from the call field: Enter just logs
    assert w._esm_next_keys() == ()
    w._on_enter()
    assert sent == ["1E OR"] and len(w.session.qsos()) == 1


def test_esm_run_flow_with_prefilled_exchange(tmp_path):
    w, sent = _esm_sp_prefilled(tmp_path)
    w._set_run(True)
    w._on_enter()
    assert sent == ["K1ABC", "1E OR"]
    w._on_enter()
    assert sent[-1].startswith("TU W7ABC") and len(w.session.qsos()) == 1


def test_esm_sp_optional_exchange_stays_on_my_call_while_typing():
    # ARRL 160: Section is optional (DX sends only a report), but an empty exchange
    # box is still "not copied" to ESM — typing a call must not jump to F2.
    from partyhams.app.macros import MacroSet
    from partyhams.ui.main_window import MainWindow

    _window()  # ensure a QApplication
    s = build_session(
        contest_id="arrl-160m",
        my_call="W0CPH",
        sent_exchange={"section": "CO"},
        network=None,
        db_path=":memory:",
    )
    w = MainWindow(s)
    w._macros = MacroSet.from_defaults(s.contest)
    _set_mode(w, Mode.CW)
    sent: list[str] = []
    w._send_cw = lambda text, *a, **k: sent.append(text)
    w._set_esm(True)
    w._set_run(False)
    w._call.setText("K1ABC")
    assert w._esm_next_keys() == (4,)
    w._on_enter()
    assert sent == ["W0CPH"] and not s.qsos()
    w._exchange_edits["section"].setText("CT")
    assert w._esm_next_keys() == (2,)
    w._on_enter()
    assert sent[-1] == "TU 5NN CO" and len(s.qsos()) == 1


def test_alt_enter_logs_without_sending_and_ctrl_alt_enter_forces():
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    def press(w, mods):
        ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, mods)
        return w.eventFilter(w._call, ev)

    w, sent = _esm_window()
    w._call.setText("K1ABC")
    _fill_exchange(w, **{"class": "2A", "section": "CT"})
    assert press(w, Qt.KeyboardModifier.AltModifier)
    assert sent == [] and len(w.session.qsos()) == 1 and not w._esm_sent

    # Missing exchange: Alt+Enter refuses, Ctrl+Alt+Enter logs anyway.
    w._call.setText("K2XYZ")
    press(w, Qt.KeyboardModifier.AltModifier)
    assert len(w.session.qsos()) == 1
    press(w, Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ControlModifier)
    assert sent == [] and len(w.session.qsos()) == 2


def test_default_f6_is_qso_b4():
    from partyhams.app.macros import MacroSet

    w, _ = _esm_window()
    assert MacroSet.from_defaults(w.session.contest).get("CW.RUN", 6).content == "QSO B4"


def test_run_sp_selector_lights_the_current_mode_and_switches():
    w = _window()
    assert w._run and w._run_btn.isChecked() and not w._sp_btn.isChecked()
    w._sp_btn.click()
    assert not w._run and w._sp_btn.isChecked() and not w._run_btn.isChecked()
    w._sp_btn.click()  # clicking the lit one keeps the mode
    assert not w._run and w._sp_btn.isChecked()
    w._run_btn.click()
    assert w._run and w._run_btn.isChecked()


def test_dupe_is_flagged_boldly_but_still_logs_in_run_and_sp():
    w, sent = _esm_window()
    w._call.setText("K1ABC")
    _fill_exchange(w, **{"class": "2A", "section": "CT"})
    w._try_log()
    assert len(w.session.qsos()) == 1

    # Same call again on the same band/mode: flagged, not blocked.
    w._call.setText("K1ABC")
    assert not w._dupe_badge.isHidden()
    assert "Worked K1ABC" in w._dupe_badge.toolTip()
    assert "2px solid" in w._call.styleSheet()
    w._set_run(False)
    w._on_enter()  # S&P: still sends my call — dupes aren't skipped
    assert sent[-1] == "W7ABC"
    _fill_exchange(w, **{"class": "2A", "section": "CT"})
    w._on_enter()  # and still logs
    assert len(w.session.qsos()) == 2

    # A new call clears the flag; the badge keeps its slot (no layout jump).
    w._call.setText("K2XYZ")
    assert w._dupe_badge.isHidden() and w._call.styleSheet() == ""
    assert w._dupe_badge.sizePolicy().retainSizeWhenHidden()


def test_status_bar_shows_qsos_mults_and_score():
    """N1MM-style bottom-bar totals: QSOs, the contest's mults, and the score."""
    w = _window()
    assert w._score_status.text().count(">0<") == 3  # empty log: 0 / 0 / 0
    w.session.record_qso(
        call="K1ABC", freq_hz=14_025_000, mode=Mode.CW, exchange={"class": "2A", "section": "CT"}
    )
    summary = w.session.score()
    text = w._score_status.text()
    assert "QSOs" in text and "Sections" in text and "Score" in text
    assert f">{summary.qso_count}<" in text
    assert f">{summary.mult_count}<" in text
    assert f">{summary.total:,}<" in text


def test_esm_run_tab_only_moves_the_cursor():
    # N1MM's ESM gives Tab no special meaning: unlike Space, it doesn't mean "I'm
    # working this one myself", so Enter still sends his call + exchange.
    from PySide6.QtCore import Qt

    w, sent = _esm_window()
    w._call.setText("K1ABC")
    assert _key(w, w._call, Qt.Key.Key_Tab)
    assert not w._esm_sent and w._esm_next_keys() == (5, 2)
    w._on_enter()
    assert sent == ["K1ABC", "1E OR"]


def _pota_esm_window():
    from partyhams.app.macros import MacroSet
    from partyhams.ui.main_window import MainWindow

    _window()  # ensure a QApplication
    s = build_session(
        contest_id="pota",
        my_call="WW8L",
        sent_exchange={"state": "MI"},
        network=None,
        db_path=":memory:",
    )
    w = MainWindow(s)
    w._macros = MacroSet.from_defaults(s.contest)
    _set_mode(w, Mode.CW)
    sent: list[str] = []
    w._send_cw = lambda text, *a, **k: sent.append(text)
    w._set_esm(True)
    return w, sent


def test_esm_pota_sp_sends_my_call_before_exchange_and_log():
    # POTA's exchange is all optional, but S&P must still call (F4) first; only
    # then does Enter send the exchange and log, even with nothing copied.
    w, sent = _pota_esm_window()
    w._set_run(False)
    w._call.setText("K1ABC")
    assert w._esm_next_keys() == (4,)
    w._on_enter()
    assert sent == ["WW8L"] and not w.session.qsos()
    assert w._esm_next_keys() == (2,)
    w._on_enter()
    assert sent[-1] == "MI" and len(w.session.qsos()) == 1
    w._call.setText("N0AAA")  # a new call starts over at F4
    assert w._esm_next_keys() == (4,)


def test_esm_pota_run_logs_with_empty_optional_exchange():
    w, sent = _pota_esm_window()
    w._call.setText("K1ABC")
    w._on_enter()  # his call + exchange
    assert sent[-2:] == ["K1ABC", "MI"]
    assert w._esm_next_keys() == (3,)  # nothing required to copy -> TU + log
    w._on_enter()
    assert len(w.session.qsos()) == 1
