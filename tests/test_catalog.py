"""The data-defined contest catalog (ported from not1mm) and the cty lookup."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from partyhams.app.session import build_session
from partyhams.contest import available, get
from partyhams.contest.base import ContestConfig
from partyhams.contest.catalog import (
    CatalogContest,
    catalog_ids,
    grid_distance_km,
    load_catalog,
)
from partyhams.core import cty
from partyhams.core.models import BANDS, QSO, Mode

_FREQ = {
    "160m": 1_830_000,
    "80m": 3_550_000,
    "60m": 5_350_000,
    "40m": 7_030_000,
    "30m": 10_110_000,
    "20m": 14_030_000,
    "17m": 18_080_000,
    "15m": 21_030_000,
    "12m": 24_900_000,
    "10m": 28_030_000,
    "6m": 50_100_000,
    "2m": 144_200_000,
    "1.25m": 222_100_000,
    "70cm": 432_100_000,
}
_MODE = {"CW": Mode.CW, "PHONE": Mode.USB, "DIGITAL": Mode.RTTY}


def _qso(call: str, band: str = "20m", mode: Mode = Mode.CW, n: int = 0, **exch: str) -> QSO:
    return QSO(
        uuid=f"u{n}-{call}",
        station_id="s",
        operator="X",
        call=call,
        freq_hz=_FREQ[band],
        mode=mode,
        exchange_rcvd=exch,
        timestamp=datetime(2026, 1, 1, n % 24, tzinfo=UTC),
    )


# --------------------------------------------------------------------------- #
# cty
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("call", "entity", "continent"),
    [
        ("W1AW", "United States", "NA"),
        ("VE3ABC", "Canada", "NA"),
        ("DL1ABC", "Fed. Rep. of Germany", "EU"),
        ("JA1XYZ", "Japan", "AS"),
        ("KH6/W1AW", "Hawaii", "OC"),
        ("W1AW/KH6", "Hawaii", "OC"),
        ("VP2E/W1AW", "Anguilla", "NA"),
        ("W1AW/P", "United States", "NA"),
    ],
)
def test_cty_lookup(call, entity, continent):
    info = cty.lookup(call)
    assert info is not None
    assert (info.entity, info.continent) == (entity, continent)


def test_cty_maritime_mobile_has_no_entity():
    assert cty.lookup("W1AW/MM") is None


@pytest.mark.parametrize(
    ("call", "prefix"),
    [("W1AW", "W1"), ("KH6/W1AW", "KH6"), ("W1AW/4", "W4"), ("DL/W1AW", "DL0"), ("RAEM", "RA0")],
)
def test_wpx_prefix(call, prefix):
    assert cty.wpx_prefix(call) == prefix


def test_grid_distance():
    assert grid_distance_km("FN31", "FN31") == pytest.approx(0, abs=1)
    # FN31 (CT) to JO62 (Berlin): ~6,300 km
    assert 6000 < grid_distance_km("FN31", "JO62") < 6600
    assert grid_distance_km("FN31", "bad") is None


# --------------------------------------------------------------------------- #
# catalog integrity
# --------------------------------------------------------------------------- #
def test_catalog_registers_every_contest():
    ids = {cid for cid, _ in available()}
    assert len(catalog_ids()) >= 90
    assert set(catalog_ids()) <= ids
    # Built-ins stay registered alongside, and keep their own definitions.
    assert {"general", "pota", "arrl-field-day"} <= ids
    assert not isinstance(get("arrl-field-day"), CatalogContest)


@pytest.mark.parametrize("entry", load_catalog(), ids=lambda e: e["id"])
def test_every_catalog_entry_scores_and_exports(entry):
    """Each entry's rules evaluate without error, from W/VE and from DX."""
    contest = get(entry["id"])
    assert contest.kind == "contest"
    valid_bands = {b.label for b in BANDS}
    assert contest.allowed_bands() <= valid_bands
    assert entry.get("summary")
    if entry.get("approximate"):
        assert entry.get("approx_note"), "approximate entries must say why"
    bands = sorted(contest.allowed_bands())
    mode = _MODE[sorted(m.value for m in contest.modes())[0]]
    for my_call in ("W7ABC", "DL5XYZ", "JA1ABC/P"):
        sent = {f.name: "5" for f in contest.exchange_fields() if f.sent}
        config = ContestConfig(my_call=my_call, sent_exchange=sent)
        contest.bind(config)
        qsos = []
        for i, call in enumerate(["W1AW", "VE3ABC", "DL1ABC/P", "JA1XYZ", "VK2ABC", "PY2ABC"]):
            exch = {
                f.name: ("FN31" if "grid" in f.name or "loc" in f.name else "12")
                for f in contest.exchange_fields()
            }
            q = _qso(call, bands[i % len(bands)], mode, i, **exch)
            q.serial_sent = i + 1
            qsos.append(q)
        summary = contest.score(qsos, config)
        assert summary.qso_count >= 1
        assert summary.total >= 0
        for q in qsos:
            line = contest.cabrillo_qso_line(q, config)
            assert line.startswith("QSO:") and q.call in line
        contest.sent_exchange_tokens(config, 7)


# --------------------------------------------------------------------------- #
# specific contests
# --------------------------------------------------------------------------- #
def _bound(contest_id: str, my_call: str, **sent: str):
    contest = get(contest_id)
    config = ContestConfig(my_call=my_call, sent_exchange=sent)
    contest.bind(config)
    return contest, config


def test_cq_ww_points_mults_and_score():
    contest, config = _bound("cq-ww-cw", "W1AW", zone="5")
    assert contest.qso_points(_qso("DL1ABC", zone="14")) == 3  # other continent
    assert contest.qso_points(_qso("VE3ABC", zone="4")) == 2  # NA, different country
    assert contest.qso_points(_qso("K6XX", zone="3")) == 0  # same country
    qsos = [
        _qso("DL1ABC", "20m", n=1, zone="14"),
        _qso("DL2XYZ", "20m", n=2, zone="14"),  # same zone + country on 20m
        _qso("DL1ABC", "40m", n=3, zone="14"),  # new band: new zone + country mult
        _qso("DL1ABC", "40m", n=4, zone="14"),  # dupe
    ]
    s = contest.score(qsos, config)
    assert s.qso_count == 3
    assert s.qso_points == 9
    assert s.mult_count == 4  # (zone 14, Germany) x (20m, 40m)
    assert s.total == 36


def test_arrl_dx_counts_only_across_the_w_ve_boundary():
    contest, config = _bound("arrl-dx-cw", "W1AW", spc="CT")
    assert contest.qso_points(_qso("DL1ABC", spc="100")) == 3
    assert contest.qso_points(_qso("K6XX", spc="CA")) == 0  # W to W doesn't count
    dx, _ = _bound("arrl-dx-cw", "DL1ABC", spc="100")
    assert dx.qso_points(_qso("W1AW", spc="CT")) == 3
    assert ("spc", "CT@20m") in dx.multipliers(_qso("W1AW", spc="CT"))


def test_wpx_prefix_mults_and_serial():
    contest, config = _bound("cq-wpx-cw", "W1AW")
    assert contest.sends_serial
    assert contest.multipliers(_qso("DL1ABC", serial="1")) == {("wpx", "DL1")}
    q = _qso("DL1ABC", serial="1")
    q.serial_sent = 42
    assert "42" in contest.cabrillo_qso_line(q, config)
    assert contest.sent_exchange_tokens(config, 42) == ["42"]


def test_sweepstakes_dupes_once_per_contest():
    contest, _ = _bound("arrl-ss-cw", "W1AW", prec="A", check="80", section="CT")
    assert contest.dupe_key(_qso("K6XX", "20m")) == contest.dupe_key(_qso("K6XX", "40m"))
    assert contest.sent_exchange_tokens(contest._config, 12) == ["12", "A", "80", "CT"]


def test_iaru_r1_field_day_portable_points():
    fixed, _ = _bound("iaru-fieldday-r1-cw", "DL1ABC")
    assert fixed.qso_points(_qso("DL2XYZ")) == 0  # fixed to fixed
    assert fixed.qso_points(_qso("DL2XYZ/P")) == 4
    portable, _ = _bound("iaru-fieldday-r1-cw", "DL1ABC/P")
    assert portable.qso_points(_qso("DL2XYZ")) == 2
    assert portable.qso_points(_qso("W1AW")) == 3


def test_cwt_callsign_multiplier():
    contest, config = _bound("cwt", "W1AW", name="HAM", member="1")
    qsos = [
        _qso("K6XX", "20m", n=1, name="BOB", member="2"),
        _qso("K6XX", "40m", n=2, name="BOB", member="2"),
        _qso("N5ZO", "40m", n=3, name="AL", member="3"),
    ]
    s = contest.score(qsos, config)
    assert (s.qso_points, s.mult_count, s.total) == (3, 2, 6)


def test_dupe_period_allows_rework_after_window():
    contest, _ = _bound("john-moyle-field-day", "VK2ABC")
    hours = contest.spec["dupe_period_hours"]
    a = _qso("VK3ABC", n=0)
    b = _qso("VK3ABC", n=int(hours))
    assert contest.dupe_key(a) != contest.dupe_key(b)


# --------------------------------------------------------------------------- #
# session integration
# --------------------------------------------------------------------------- #
def test_session_assigns_per_station_serials():
    session = build_session(
        contest_id="cq-wpx-cw", my_call="W1AW", sent_exchange={}, network=None, hunters_db=None
    )
    assert session.next_serial() == 1
    q1 = session.record_qso(
        call="DL1ABC", freq_hz=14_030_000, mode=Mode.CW, exchange={"serial": "5"}
    )
    q2 = session.record_qso(
        call="JA1XYZ", freq_hz=14_031_000, mode=Mode.CW, exchange={"serial": "9"}
    )
    assert (q1.serial_sent, q2.serial_sent) == (1, 2)
    session.delete_qso(q2)
    assert session.next_serial() == 3  # a deleted QSO keeps its number
    assert session.score().total == 3 * 1  # DL from W: 3 pts x 1 prefix


def test_non_serial_contests_send_no_serial():
    session = build_session(
        contest_id="cq-ww-cw",
        my_call="W1AW",
        sent_exchange={"zone": "5"},
        network=None,
        hunters_db=None,
    )
    q = session.record_qso(call="DL1ABC", freq_hz=14_030_000, mode=Mode.CW, exchange={"zone": "14"})
    assert q.serial_sent is None
    assert session.score().total == 3 * 2


# --------------------------------------------------------------------------- #
# default F-key macros
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("entry", load_catalog(), ids=lambda e: e["id"])
def test_every_catalog_contest_has_full_default_macro_banks(entry):
    banks = get(entry["id"]).default_macros()
    assert set(banks) == {"CW.RUN", "CW.SP", "PHONE.RUN", "PHONE.SP"}
    for macros in banks.values():
        assert [m.key for m in macros] == list(range(1, 13))
    run = banks["CW.RUN"]
    assert run[0].content.startswith("CQ ")
    # N1MM split: ESM Run sends F5 (their call) then F2 (the exchange alone).
    assert "{CALL}" not in run[1].content
    assert run[4].content == "{CALL}"
    assert "{LOG}" in run[2].content


def _expand_run_exchange(contest_id: str, my_call: str, serial: int | None, **sent: str):
    """Expand CW Run F2 the way the entry window does (see _macro_context)."""
    from partyhams.app.macros import expand

    contest, config = _bound(contest_id, my_call, **sent)
    ctx = {
        "MYCALL": my_call,
        "CALL": "K6XX",
        "EXCH": " ".join(contest.sent_exchange_tokens(config, serial)),
        "SN": str(serial) if serial is not None else "",
        **{k.upper(): v for k, v in sent.items()},
    }
    text, _ = expand(contest.default_macros()["CW.RUN"][1].content, ctx)
    return text


def test_default_exchange_macros_send_each_contests_exchange():
    assert _expand_run_exchange("cq-ww-cw", "W1AW", None, zone="5") == "5NN 5"
    assert _expand_run_exchange("cq-wpx-cw", "W1AW", 17) == "5NN 17"
    # NAQP exchanges no RST: name + location only.
    assert _expand_run_exchange("naqp-cw", "W1AW", None, name="HAM", spc="CT") == "HAM CT"
    # Sweepstakes sends our call in the middle of the exchange (catalog override).
    ss = _expand_run_exchange("arrl-ss-cw", "W1AW", 12, prec="A", check="80", section="CT")
    assert ss == "12 A W1AW 80 CT"


def test_default_cq_uses_the_contests_word():
    assert get("cq-ww-cw").default_macros()["CW.RUN"][0].content == (
        "CQ TEST {MYCALL} {MYCALL} TEST"
    )
    assert get("arrl-ss-cw").default_macros()["CW.RUN"][0].content.startswith("CQ SS ")
    assert get("cwt").default_macros()["CW.RUN"][0].content.startswith("CQ CWT ")


def test_saved_macros_still_win_over_catalog_defaults(tmp_path):
    from partyhams.app.macros import MacroSet, load_macros, save_macros

    contest = get("cq-ww-cw")
    assert load_macros(contest, tmp_path).get("CW.RUN", 1).content.startswith("CQ TEST")
    edited = MacroSet.from_defaults(contest)
    edited.get("CW.RUN", 1).content = "CQ CQ {MYCALL}"
    save_macros(contest.id, edited, tmp_path)
    assert load_macros(contest, tmp_path).get("CW.RUN", 1).content == "CQ CQ {MYCALL}"


def test_every_catalog_contest_f6_is_qso_b4():
    for entry in load_catalog():
        banks = get(entry["id"]).default_macros()
        assert banks["CW.RUN"][5].label == "QSO B4", entry["id"]
        assert banks["CW.SP"][5].content == "QSO B4", entry["id"]
