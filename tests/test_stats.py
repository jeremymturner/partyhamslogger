"""Statistics: the dataset, the queries behind a panel, and saved dashboards (no Qt)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from partyhams.app.session import build_session
from partyhams.app.state import AppState, load_state, save_state
from partyhams.core.models import QSO, Mode
from partyhams.stats import Dashboard, Dataset, PanelSpec, StatsSettings, compute, previous_totals
from partyhams.stats.compute import OTHER, on_air_hours, to_csv_rows
from partyhams.stats.views import SPLIT_MEASURES, starter_dashboards

T0 = datetime(2026, 6, 27, 18, 0, tzinfo=UTC)
CW20, CW40, PH20 = (14_040_000, Mode.CW), (7_030_000, Mode.CW), (14_250_000, Mode.USB)


def qso(minute, call, op="AA1A", slot=CW20, section="OR", **kw) -> QSO:
    return QSO(
        uuid=f"{minute:08.2f}-{call}", station_id=kw.pop("station_id", "s1"), operator=op,
        call=call, timestamp=T0 + timedelta(minutes=minute), freq_hz=slot[0], mode=slot[1],
        exchange_rcvd={"class": "2A", "section": section},
    )  # fmt: skip


def session(contest="arrl-field-day"):
    return build_session(
        contest_id=contest, my_call="W7PH", sent_exchange={"class": "3A", "section": "OR"},
        network=None, hunters_db=None,
    )  # fmt: skip


def dataset(qsos, contest="arrl-field-day") -> Dataset:
    s, data = session(contest), Dataset()
    data.update(sorted(qsos, key=lambda q: q.timestamp), s.contest, s.config)
    return data


def run(data, now_minute=600.0, window="all", filters=None, **spec):
    now = (T0 + timedelta(minutes=now_minute)).timestamp()
    return compute(data, PanelSpec(**spec), now=now, window=window, filters=filters)


def table(result) -> dict:
    return {row.key: row.values if result.split else row.total for row in result.rows}


LOG = [
    qso(0, "K1A"), qso(1, "K1B", slot=PH20, section="EMA"), qso(2, "K1C", op="BB2B"),
    qso(3, "K1A", op="BB2B"),  # a dupe of the first
    qso(4, "K1A", slot=CW40), qso(65, "VE3X", op="BB2B", section="ONE"),
]  # fmt: skip


# --- dataset ---------------------------------------------------------------- #
def test_points_and_multipliers_agree_with_the_contest_score():
    s, data = session(), dataset(LOG)
    score = s.contest.score(LOG, s.config)
    assert sum(data.points) == score.qso_points
    assert sum(data.new_mults) == score.mult_count == 3
    assert data.dupes == [False, False, False, True, False, False]


def test_adding_a_qso_matches_a_rebuild_and_an_edit_is_noticed():
    s, data = session(), Dataset()
    data.update(LOG[:4], s.contest, s.config)
    for dim in ("area", "country", "hour"):
        data.column(dim)  # columns already in use must grow too
    assert data.update(LOG, s.contest, s.config)
    fresh = dataset(LOG)
    assert data.points == fresh.points and data.new_mults == fresh.new_mults
    for dim in ("area", "country", "hour"):
        assert data.column(dim) == fresh.column(dim)
    assert not data.update(LOG, s.contest, s.config)  # nothing new
    edited = [*LOG[:-1], qso(65, "VE3X", op="CC3C")]
    assert data.update(edited, s.contest, s.config)
    assert data.column("operator")[-1] == "CC3C"


def test_area_follows_the_contest():
    assert dataset(LOG).dimension("area").label == "Section"
    general = dataset([qso(0, "DL1AA")], "general")
    assert general.column("area") == ["Fed. Rep. of Germany"]
    assert not general.has_dimension("ex:section") or general.qsos[0].exchange_rcvd


def test_bands_are_in_frequency_order():
    data = dataset(LOG)
    assert [key for key, _label, _n in data.values("band")] == ["40m", "20m"]


# --- grouping --------------------------------------------------------------- #
def test_group_and_split_add_up():
    r = run(dataset(LOG), group="operator", split="mode_group")
    assert [c.key for c in r.columns] == ["CW", "PHONE"]
    assert table(r) == {"AA1A": [2, 1], "BB2B": [3, 0]}
    assert r.totals == [5, 1] and r.total == 6


def test_sort_and_limit():
    data = dataset(LOG)
    assert [r.key for r in run(data, group="call", limit=1).rows] == ["K1A"]
    assert run(data, group="call", limit=1).matched == 4
    names = [r.key for r in run(data, group="call", sort="name_desc").rows]
    assert names == ["VE3X", "K1C", "K1B", "K1A"]
    by_phone = run(data, group="operator", split="mode_group", sort="value", sort_column="PHONE")
    assert by_phone.rows[0].key == "AA1A"


def test_percentages():
    data = dataset(LOG)
    share = run(data, group="operator", split="mode_group", show_as="share")
    assert table(share)["AA1A"] == pytest.approx([66.67, 33.33], abs=0.01)
    whole = run(data, group="operator", show_as="percent")
    assert table(whole) == {"AA1A": 50, "BB2B": 50}
    # A rate has no whole to be a part of.
    assert not run(data, group="operator", measure="rate", show_as="percent").percent


def test_timeline_keeps_quiet_steps_and_runs_up():
    r = run(dataset(LOG), group="time", bucket=30)
    assert [row.total for row in r.rows] == [5, 0, 1]
    assert r.rows[0].long == "Sat 27 Jun 18:00–18:30Z"
    running = run(dataset(LOG), group="time", bucket=30, show_as="running")
    assert [row.total for row in running.rows] == [5, 5, 6]


def test_unfinished_step_is_marked():
    r = run(dataset(LOG), now_minute=70, group="time", bucket=30)
    assert [row.partial for row in r.rows] == [False, False, True]


def test_many_series_fold_into_other_without_losing_any():
    log = [qso(i, f"K{i}A", op=f"OP{i % 11}") for i in range(40)]
    r = run(dataset(log), group="band", split="operator", chart="bars")
    assert len(r.columns) == 8 and r.columns[-1].key == OTHER
    assert sum(r.rows[0].values) == 40
    assert len(run(dataset(log), group="band", split="operator", chart="table").columns) == 11


def test_comparing_days_leaves_unworked_hours_blank():
    log = [qso(0, "K1A"), qso(24 * 60 - 60, "K1B")]  # 18Z Saturday, 17Z Sunday
    r = run(dataset(log), group="hour", split="day", chart="line")
    assert r.rows[17].values == [None, 1] and r.rows[18].values == [1, None]
    assert r.rows[20].values == [0, None]


# --- rates ------------------------------------------------------------------ #
def test_on_air_hours_skips_breaks():
    assert on_air_hours([]) == 0
    assert on_air_hours([0]) == 0.5
    every_minute = [i * 60 for i in range(60)]
    assert on_air_hours(every_minute) == pytest.approx(1)
    later = [t + 10 * 3600 for t in every_minute]
    assert on_air_hours(every_minute + later) == pytest.approx(2)


def test_operator_rate_is_over_their_own_time_on_the_air():
    log = [qso(i, f"K{i}A") for i in range(60)]
    log += [qso(300 + i / 2, f"N{i}B", op="BB2B") for i in range(60)]
    r = run(dataset(log), measure="rate", group="operator")
    assert table(r) == pytest.approx({"AA1A": 60, "BB2B": 120})
    assert r.total == pytest.approx(120 / 1.5)


def test_section_rate_shares_the_time_so_parts_add_up():
    log = [qso(i, f"K{i}A", section="OR" if i % 4 else "EMA") for i in range(60)]
    r = run(dataset(log), measure="rate", group="area")
    assert table(r) == pytest.approx({"OR": 45, "EMA": 15})
    # Filtering to one section doesn't shorten the hours either.
    only = run(dataset(log), measure="rate", group="area", filters={"area": ["EMA"]})
    assert table(only) == pytest.approx({"EMA": 15})


def test_timeline_rate_is_scaled_from_the_step():
    log = [qso(i, f"K{i}A") for i in range(30)]
    r = run(dataset(log), measure="rate", group="time", bucket=15)
    assert [row.total for row in r.rows] == [60, 60]
    assert r.stackable


def test_ranged_timeline_starts_on_a_whole_step():
    log = [qso(m, f"K{m}A") for m in range(0, 184)]  # one a minute: 60/h throughout
    r = run(dataset(log), now_minute=183.5, measure="rate", group="time", window="1h")
    assert r.bucket_s == 300
    assert [row.total for row in r.rows if not row.partial] == [60] * 12
    # A step longer than the range would drag in QSOs from well before it.
    assert run(dataset(log), now_minute=183.5, group="time", window="1h", bucket=1440).total < 70


def test_long_timelines_get_longer_steps_and_keep_every_qso():
    month = [qso(h * 60, f"K{h}A") for h in range(0, 30 * 24, 2)]
    r = run(dataset(month), group="time", bucket=60, show_as="running")
    assert r.bucket_s == 7200 and len(r.rows) <= 500
    assert r.rows[-1].total == len(month)
    years = [qso(d * 1440, f"K{d}A") for d in range(0, 1500, 10)]
    r = run(dataset(years), group="time", show_as="running")
    assert len(r.rows) <= 500 and r.rows[-1].total == len(years)
    assert "–" in r.rows[0].long


def test_a_sorted_timeline_table_still_draws_in_time_order():
    log = [qso(m, f"K{m}A") for m in (0, 60, 61, 62, 120)]
    spec = {"group": "time", "bucket": 60, "sort": "value"}
    assert [r.total for r in run(dataset(log), chart="table", **spec).rows] == [3, 1, 1]
    for chart in ("bars", "line", "heatmap"):
        assert [r.total for r in run(dataset(log), chart=chart, **spec).rows] == [1, 3, 1]


@pytest.mark.parametrize("group,split", [("time", ""), ("hour", "day"), ("", "time")])
def test_big_numbers_with_no_qsos(group, split):
    spec = PanelSpec(chart="number", group=group, split=split, window="1h")
    for data in (dataset([]), dataset(LOG)):
        assert compute(data, spec, now=T0.timestamp() + 90_000).message
        previous_totals(data, spec, now=T0.timestamp() + 90_000)


# --- ranges, filters, comparisons -------------------------------------------- #
def test_last_hour_and_the_hour_before():
    log = [qso(m, f"K{m}A") for m in (0, 5, 70, 80, 90, 125)]
    data = dataset(log)
    r = run(data, now_minute=130, group="", chart="number", window="1h")
    assert r.total == 4
    now = (T0 + timedelta(minutes=130)).timestamp()
    spec = PanelSpec(group="", chart="number", window="1h")
    assert previous_totals(data, spec, now=now) == {None: 0}
    early = (T0 + timedelta(minutes=95)).timestamp()
    assert previous_totals(data, spec, now=early) == {}  # the log isn't two hours old


def test_a_finished_log_counts_back_from_its_last_qso():
    data = dataset([qso(m, f"K{m}A") for m in (0, 70, 80, 125)])
    last, hour = data.times[-1], 3600
    assert data.as_of(last + 10 * hour) == last + 10 * hour  # asleep, not finished
    now = data.as_of(last + 1000 * hour)
    assert now == last
    spec = PanelSpec(group="time", window="1h")
    r = compute(data, spec, now=now)
    assert r.total == 3 and [row.partial for row in r.rows].count(True) == 1
    assert compute(data, spec, now=now, window="today").total == 3
    assert Dataset().as_of(5.0) == 5.0


def test_panel_and_dashboard_filters_both_apply():
    r = run(dataset(LOG), group="call", filters={"operator": ["BB2B"]})
    assert set(table(r)) == {"K1C", "K1A", "VE3X"}
    now = T0.timestamp() + 36_000
    spec = PanelSpec(group="call", filters={"area": ["ONE"]})
    both = compute(dataset(LOG), spec, now=now, filters={"operator": ["AA1A"]})
    assert both.message == "No QSOs match the filters."


@pytest.mark.parametrize(
    "spec",
    [
        {"group": "ex:grid"},  # not in Field Day
        {"group": "band", "split": "band"},
        {"group": "operator", "split": "time", "chart": "bars"},
        {"group": "area", "measure": "hours"},
        {"group": "operator", "split": SPLIT_MEASURES, "chart": "bars"},
        {"group": "nonsense"},
    ],
)
def test_impossible_panels_say_why(spec):
    assert run(dataset(LOG), **spec).message


def test_scoreboard_and_csv():
    r = run(
        dataset(LOG), group="operator", split=SPLIT_MEASURES, chart="table",
        columns=["qsos", "dupes", "points"], sort="value", sort_column="points",
    )  # fmt: skip
    assert table(r) == {"AA1A": [3, 0, 5], "BB2B": [3, 1, 4]}
    assert to_csv_rows(r) == [
        ["Operator", "QSOs", "Dupes", "QSO points"],
        ["AA1A", "3", "0", "5"],
        ["BB2B", "3", "1", "4"],
    ]


@pytest.mark.parametrize("contest", ["arrl-field-day", "pota", "general", "cq-ww-cw"])
def test_starter_dashboards_work_in_every_kind_of_log(contest):
    for log in ([], LOG):
        data = dataset(log, contest)
        for board in starter_dashboards():
            for spec in board.panels:
                now = (T0 + timedelta(minutes=70)).timestamp()
                message = compute(data, spec, now=now, window=board.window).message
                assert not message or message.startswith("No QSOs"), (spec, message)
                assert log == [] or not message, (spec, message)


# --- saved dashboards ------------------------------------------------------- #
def test_settings_survive_the_state_file(tmp_path):
    mine = PanelSpec(group="band", split="day", filters={"day": [1_782_518_400]}, width=3)
    settings = StatsSettings([Dashboard("Mine", "4h", [mine])], window_open=True)
    path = tmp_path / "state.json"
    save_state(AppState(stats=settings.to_dict()), path)
    assert StatsSettings.from_dict(load_state(path).stats) == settings


def test_damaged_settings_fall_back():
    assert len(StatsSettings.from_dict({}).dashboards) == len(starter_dashboards())
    assert StatsSettings.from_dict({"dashboards": "x"}).dashboards
    bad = {
        "dashboards": [{"name": None, "window": [], "panels": [
            7, {"chart": "pie", "measure": ["x"], "width": 99, "limit": "z", "filters": {"a": 1}},
        ]}],
        "current": 12,
    }  # fmt: skip
    out = StatsSettings.from_dict(json.loads(json.dumps(bad)))
    assert out.current == 0
    assert out.dashboards[0].panels[1] == PanelSpec(width=4)
