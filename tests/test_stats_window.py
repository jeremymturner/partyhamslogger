"""The Statistics window over a real session: live updates, editing, filters."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from partyhams.app.session import build_session  # noqa: E402
from partyhams.core.models import Mode  # noqa: E402
from partyhams.stats import Dashboard, PanelSpec, StatsSettings  # noqa: E402
from partyhams.stats.compute import OTHER  # noqa: E402


def _pump(seconds: float = 0.0) -> None:
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    if seconds:
        loop = QEventLoop()
        QTimer.singleShot(round(seconds * 1000), loop.quit)
        loop.exec()
    for _ in range(3):
        QApplication.processEvents()


def _session():
    return build_session(
        contest_id="arrl-field-day", my_call="W7PH", operator="AA1A",
        sent_exchange={"class": "3A", "section": "OR"}, network=None, hunters_db=None,
    )  # fmt: skip


def _log(session, call, op="AA1A", freq=14_040_000, mode=Mode.CW, section="OR"):
    session.set_operator(op)
    return session.record_qso(
        call=call, freq_hz=freq, mode=mode, exchange={"class": "2A", "section": section}
    )


@pytest.fixture
def window():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.stats_window import StatisticsWindow

    QApplication.instance() or QApplication([])
    session = _session()
    _log(session, "K1A")
    _log(session, "K1B", op="BB2B", freq=14_250_000, mode=Mode.USB, section="EMA")
    board = Dashboard("Mine", panels=[
        PanelSpec(group="operator", split="mode_group"),
        PanelSpec(chart="table", group="area"),
    ])  # fmt: skip
    w = StatisticsWindow(StatsSettings([board]))
    w.saved = []
    w.on_change_settings = lambda s: w.saved.append(s.to_dict())
    w.set_session(session)
    w.show()
    _pump()
    yield w
    w.shut_down()


def _totals(panel) -> dict:
    return {row.key: row.total for row in panel._result.rows}


def test_it_has_no_parent_and_follows_the_log_live(window):
    assert window.parent() is None and window.isWindow()
    assert _totals(window._panels[0]) == {"AA1A": 1, "BB2B": 1}
    for call in ("K1C", "K1D", "K1E"):  # a burst is one redraw
        _log(window.session, call)
    assert window._soon.isActive()
    _pump(0.3)
    assert _totals(window._panels[0]) == {"AA1A": 4, "BB2B": 1}
    assert window._panels[1].table.item(0, 1).text() == "4"


def test_pause_holds_still_and_then_catches_up(window):
    window._pause.setChecked(True)
    _log(window.session, "K1C")
    _pump(0.3)
    assert _totals(window._panels[0])["AA1A"] == 1
    window._pause.setChecked(False)
    assert _totals(window._panels[0])["AA1A"] == 2


def test_a_finished_log_says_so_until_the_next_qso(window):
    import time

    window.board.panels[0].window = "1h"
    window.clock = lambda: time.time() + 100 * 3600
    window.refresh()
    assert _totals(window._panels[0]) == {"AA1A": 1, "BB2B": 1}
    assert window._last.text().startswith("Finished log") and window._last.toolTip()
    window.clock = time.time
    window.refresh()
    assert window._last.text().startswith("Last: K1B") and not window._last.toolTip()


def test_switching_logs_lets_go_of_the_old_one(window):
    old, new = window.session, _session()
    window.set_filter("operator", ["AA1A"])
    window.set_session(None)
    window.set_session(new)
    assert window._log_changed not in old._listeners
    assert window.isVisible() and window.filters == {}
    assert window._panels[0]._result.message == "No QSOs in this log yet."


def test_clicking_a_mark_filters_everything_and_again_undoes_it(window):
    panel = window._panels[0]
    panel._picked("BB2B", None)
    _pump()
    assert window.filters == {"operator": ["BB2B"]} and window._chips.count() == 1
    assert _totals(window._panels[1]) == {"EMA": 1}
    panel._picked("BB2B", None)
    _pump()
    assert window.filters == {} and window._chips.count() == 0


def test_clicking_a_part_narrows_the_filter_already_on(window):
    panel = window._panels[0]
    panel._picked("AA1A", None)
    _pump()
    panel._picked("AA1A", "CW")
    _pump()
    assert window.filters == {"operator": ["AA1A"], "mode_group": ["CW"]}
    panel._picked("AA1A", "CW")
    _pump()
    assert window.filters == {}


def test_table_rows_grow_with_the_font(window):
    from PySide6.QtWidgets import QApplication

    from partyhams.ui import style

    table, app = window._panels[1].table, QApplication.instance()
    family, size = style.active_font()
    try:
        style.apply_font(app, family, 28)
        window.restyle()
        _pump()
        assert table.rowHeight(0) >= table.fontMetrics().height() + 6
    finally:
        style.apply_font(app, family, size)


def test_every_chart_paints_and_answers_the_mouse(window):
    chart = window._panels[0].chart
    for kind in ("bars", "line", "heatmap", "number"):
        for group in ("operator", "time", "hour", ""):
            for stacked in (True, False):
                window._panels[0].spec = PanelSpec(
                    chart=kind, group=group, split="mode_group", stacked=stacked
                )
                window.refresh()
                assert not chart.grab().isNull()
                assert chart._hits or chart._crosshair, (kind, group)


def test_sorting_by_a_heading_is_saved(window):
    table = window._panels[1].table
    table._heading_clicked(0)
    assert [table.item(r, 0).text() for r in range(2)] == ["EMA", "OR"]
    table._heading_clicked(0)
    assert [table.item(r, 0).text() for r in range(2)] == ["OR", "EMA"]
    assert window.saved[-1]["dashboards"][0]["panels"][1]["sort"] == "name_desc"


def test_adding_and_editing_a_panel(window):
    window.add_panel()
    editor = window._dialog
    editor._measure.setCurrentIndex(editor._measure.findData("rate"))
    editor._group.setCurrentIndex(editor._group.findData("band"))
    editor._split.setCurrentIndex(editor._split.findData("time"))
    assert editor._chart.currentData() == "heatmap"  # bars can't be split by time
    assert editor._preview._result.rows
    editor._rows[0].set("operator", ["AA1A"])
    editor.accept()
    _pump()
    added = window.board.panels[-1]
    assert (added.measure, added.group, added.split) == ("rate", "band", "time")
    assert added.filters == {"operator": ["AA1A"]}
    assert len(window._panels) == 3 and len(window.saved[-1]["dashboards"][0]["panels"]) == 3

    window.edit_panel(window._panels[2])
    window._dialog._title.setText("Not this")
    window._dialog.reject()
    assert window.board.panels[2].title == ""


def test_editor_wont_save_what_cannot_work(window):
    window.add_panel()
    editor = window._dialog
    editor._split.setCurrentIndex(editor._split.findData("operator"))
    assert not editor._ok.isEnabled() and editor._preview._result.message
    editor.reject()


def test_moving_copying_and_removing_panels(window):
    first, second = window._panels
    window._step_panel(first, 1)
    assert [p.chart for p in window.board.panels] == ["table", "bars"]
    window._duplicate_panel(window._panels[0])
    window._remove_panel(window._panels[0])
    _pump()
    assert [p.chart for p in window.board.panels] == ["table", "bars"]
    assert len(window._panels) == 2


def test_dashboards(window):
    window._insert(Dashboard("Second"))
    assert window._tabs.count() == 2 and window.board.name == "Second" and not window._panels
    window.restore_starters()
    assert window._tabs.count() == 8 and window.board.name == "Overview"
    window._tabs.moveTab(0, 1)
    assert [b.name for b in window.settings.dashboards[:2]] == ["Second", "Mine"]
    for _ in range(9):
        window._delete_board()
    assert window._tabs.count() == 1  # never none


def test_closing_is_remembered_but_quitting_with_it_open_reopens_it(window):
    window.open()
    window.close()
    assert window.saved[-1]["window_open"] is False
    window.open()
    window.shut_down()
    assert window.saved[-1]["window_open"] is True and window.saved[-1]["geometry"]


def test_csv_of_a_split_panel(window):
    assert window._panels[0].csv_text() == ("Operator,CW,Phone,Total\nAA1A,1,0,1\nBB2B,0,1,1\n")


def test_colours_stay_with_their_owner():
    from partyhams.ui.stats_charts import ColorBook, nice_ticks

    book = ColorBook()
    before = book.slots("operator", ["A", "B", "C"])
    assert book.slots("operator", ["C", "A"]) == [before[2], before[0]]
    many = book.slots("operator", [*"DEFGHIJ", OTHER])
    assert len(set(many)) == 8 and many[-1] is None
    assert nice_ticks(47, 4) == [0, 20, 40, 60]


def test_panels_pack_into_gaps():
    from partyhams.ui.stats_window import pack

    assert pack([(1, 1), (4, 1), (3, 1)], 4) == [(0, 0, 1, 1), (1, 0, 1, 4), (0, 1, 1, 3)]
    assert pack([(4, 1), (1, 1)], 2) == [(0, 0, 1, 2), (1, 0, 1, 1)]


@pytest.mark.parametrize("width", [1100, 760, 500])
def test_no_dashboard_runs_off_the_edge(window, width):
    window.restore_starters()
    window.resize(width, 760)
    for index, board in enumerate(window.settings.dashboards):
        for view in ("world", "continent", "country"):
            for panel in board.panels:
                panel.map_view = view
            window._tabs.setCurrentIndex(index)
            window._show_board()
            _pump()
            body, room = window._scroll.widget(), window._scroll.viewport()
            assert body.width() == room.width(), (board.name, view)


def test_the_view_menu_opens_it():
    from partyhams.ui.main_window import MainWindow

    opened = []
    main = MainWindow(_session())
    action = next(a for a in main._view_menu.actions() if a.text() == "Statistics…")
    action.trigger()  # nothing to open yet: no harm done
    main.on_open_stats = lambda: opened.append(True)
    action.trigger()
    assert opened == [True]
    main.close()
