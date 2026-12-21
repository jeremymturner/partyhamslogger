"""Bandmap logic: mode inference, entries, call hint, next spot, label layout."""

from __future__ import annotations

import pytest

from partyhams.app.cluster_settings import ClusterSettings, parse_endpoint
from partyhams.cluster import parse_spot
from partyhams.cluster.bandmap import Bandmap, infer_mode, layout_labels, next_entry
from partyhams.cluster.pota_spots import Park, PotaSpot
from partyhams.cluster.spot_filter import SpotFilter, base_call
from partyhams.core.models import Mode, ModeGroup, band_for_freq

CW, PHONE, DIGITAL = ModeGroup.CW, ModeGroup.PHONE, ModeGroup.DIGITAL


def _spot(call: str, khz: float, comment: str = "CW"):
    return parse_spot(f"DX de W3LPL-#: {khz:.1f} {call} {comment} 1234Z")


def _bandmap(*spots, now: float = 0.0) -> Bandmap:
    bm = Bandmap()
    for spot in spots:
        bm.add(_spot(*spot), now)
    return bm


@pytest.mark.parametrize(
    ("khz", "comment", "mode"),
    [
        (14025, "", Mode.CW),
        (14250, "", Mode.USB),
        (7200, "", Mode.LSB),
        (14074.5, "", Mode.FT8),
        (14085, "", Mode.RTTY),
        (14030, "FT8 -10 dB", Mode.FT8),  # the comment beats the band plan
        (14200, "24 dB 22 WPM CQ", Mode.CW),
        (3800, "loud SSB", Mode.LSB),
        (14085, "RTTY contest", Mode.RTTY),
        (14040, "tnx fm ohio", Mode.CW),  # "from", not the mode
        (14230, "tnx FM Tim", Mode.USB),
        (29600, "FM simplex", Mode.FM),
        (146520, "FM", Mode.FM),
    ],
)
def test_infer_mode(khz, comment, mode):
    hz = int(khz * 1000)
    assert infer_mode(hz, band_for_freq(hz).label, comment) == mode


def test_respot_moves_the_station_and_band_or_mode_keeps_both():
    bm = _bandmap(("K1ABC", 14025), ("K1ABC", 14025.2), ("K1ABC", 7025), ("K1ABC", 14250, "SSB"))
    assert [e.freq_hz for e in bm.entries("20m", ModeGroup.CW)] == [14_025_200]
    assert len(bm) == 3
    assert bm.add(_spot("K1ABC", 13000), 0) is None  # out of band


def test_expire_counts_from_the_latest_spot():
    bm = _bandmap(("K1ABC", 14025), ("W2XYZ", 14030))
    bm.add(_spot("K1ABC", 14025), 500.0)
    assert bm.expire(700.0, 600) is True
    assert [e.call for e in bm.entries()] == ["K1ABC"]
    assert bm.expire(700.0, 600) is False


def test_at_picks_the_closest_in_tolerance_and_mode():
    bm = _bandmap(("K1ABC", 14025), ("W2XYZ", 14025.3), ("N5DEF", 14074.0, "FT8"))
    assert bm.at(14_025_250, ModeGroup.CW, 300).call == "W2XYZ"
    assert bm.at(14_025_700, ModeGroup.CW, 300) is None
    assert bm.at(14_025_000, ModeGroup.PHONE, 300) is None
    assert bm.at(14_074_000, ModeGroup.DIGITAL, 300) is None  # FT8 shares a frequency


def test_next_entry_steps_both_ways_through_shared_frequencies_without_wrapping():
    bm = _bandmap(("A1A", 14020), ("B1B", 14025), ("C1C", 14025), ("D1D", 14030))
    entries = bm.entries()
    seen, freq, current = [], 14_010_000, None
    while (e := next_entry(entries, freq, +1, current)) is not None:
        seen.append(e.call)
        freq, current = e.freq_hz, e
    assert seen == ["A1A", "B1B", "C1C", "D1D"]
    assert next_entry(entries, freq, -1, current).call == "C1C"
    # Having tuned away, position is the dial's, not the last jump's.
    assert next_entry(entries, 14_022_000, +1, current).call == "B1B"
    assert next_entry(entries, 14_010_000, +1, None, lambda e: e.call == "D1D").call == "D1D"


def test_next_entry_skips_the_same_station_respotted_slightly_higher():
    bm = _bandmap(("A1A", 14020), ("B1B", 14025))
    current = bm.entries()[0]
    bm.add(_spot("A1A", 14020.1), 1.0)
    assert next_entry(bm.entries(), current.freq_hz, +1, current).call == "B1B"


def test_next_entry_moves_on_after_zero_beating_the_current_station():
    entries = _bandmap(("A1A", 14020), ("B1B", 14025), ("C1C", 14030)).entries()
    current = entries[1]
    for dial in (14_024_950, 14_025_050):
        assert next_entry(entries, dial, +1, current, tolerance_hz=300).call == "C1C"
        assert next_entry(entries, dial, -1, current, tolerance_hz=300).call == "A1A"


def test_layout_labels_never_overlap_and_stay_inside():
    ys = [0, 1, 2, 50, 97, 98, 99]
    out = layout_labels(ys, 100, 10)
    assert all(b - a >= 10 - 1e-9 for a, b in zip(out, out[1:], strict=False))
    assert out[0] >= 5 and out[-1] <= 95
    assert out[3] == 50  # nothing nearby: exactly on its frequency


def test_settings_round_trip_and_reject_nonsense():
    s = ClusterSettings(endpoint="my.node:7300", custom=["my.node:7300"], tolerance_hz=200)
    assert ClusterSettings.from_dict(s.to_dict()) == s
    bad = ClusterSettings.from_dict(
        {
            "endpoint": "a b c",
            "custom": [3, "x:99999"],
            "spot_minutes": 0,
            "tolerance_hz": "300",
            "mode_filter": "??",
            "autoconnect": 1,
        }
    )
    assert bad == ClusterSettings(spot_minutes=1)


def test_parse_endpoint():
    assert parse_endpoint("a.b:7300") == ("a.b", 7300)
    assert parse_endpoint(" a.b 7300 ") == ("a.b", 7300)
    assert parse_endpoint("a.b") == ("a.b", 23)
    for bad in ("", "a.b:x", "a.b:0", "a:b:c"):
        assert parse_endpoint(bad) is None


def _heard(*spots) -> Bandmap:
    """A bandmap from (spotter, khz, call[, comment]) heard one second apart."""
    bm = Bandmap()
    for t, (spotter, khz, call, *comment) in enumerate(spots):
        text = comment[0] if comment else "CW"
        bm.add(parse_spot(f"DX de {spotter}: {khz:.1f} {call} {text} 1234Z"), float(t))
    return bm


def _calls(bm: Bandmap, **filters) -> list[str]:
    bm.filter = SpotFilter(**filters)
    return [e.call for e in bm.entries()]


def test_base_call():
    assert [base_call(c) for c in ("KM3T-2-#", "W3LPL-#", "VE7CC-1", "K1AR")] == [
        "KM3T", "W3LPL", "VE7CC", "K1AR"
    ]  # fmt: skip


def test_filter_by_source():
    bm = _heard(
        ("W3LPL-#", 14010, "A1A"),
        ("K1AR", 14020, "B1B"),
        ("K3LR", 14030, "C1C", "24 dB 22 WPM CQ"),  # a skimmer whose "-#" was dropped
    )
    assert _calls(bm, source="people") == ["B1B"]
    assert _calls(bm, source="skimmers") == ["A1A", "C1C"]
    assert _calls(bm) == ["A1A", "B1B", "C1C"]  # loosening brings them back


def test_filter_by_continent_of_spotter_and_station():
    bm = _heard(("K1AR", 14010, "DL1AA"), ("G4ABC", 14020, "W1AW"), ("G4ABC", 14030, "JA1XYZ"))
    assert _calls(bm, spotter_continents=frozenset({"NA"})) == ["DL1AA"]
    assert _calls(bm, dx_continents=frozenset({"EU", "AS"})) == ["DL1AA", "JA1XYZ"]
    assert _calls(bm, hide_country="United States") == ["DL1AA", "JA1XYZ"]


def test_min_skimmers_counts_different_skimmers_and_trusts_people():
    bm = _heard(
        ("W3LPL-#", 14010, "BUST"),
        ("W3LPL-#", 14010, "BUST"),
        ("W3LPL-2-#", 14010, "BUST"),  # the same station's second skimmer
        ("W3LPL-#", 14020, "GOOD"),
        ("K3LR-#", 14020, "GOOD"),
        ("K1AR", 14030, "HUMAN"),
    )
    assert _calls(bm, min_skimmers=2) == ["GOOD", "HUMAN"]
    # A spot arriving after the filter is set counts straight away.
    bm.add(parse_spot("DX de K3LR-#: 14010.0 BUST CW 1235Z"), 10.0)
    assert [e.call for e in bm.entries()] == ["BUST", "GOOD", "HUMAN"]


def test_filtering_a_spotter_uses_the_other_spotters_frequency():
    bm = _heard(("K1AR", 14020, "DL1AA"), ("BAD1X", 14027, "DL1AA"))
    assert bm.entries()[0].freq_hz == 14_027_000
    bm.filter = SpotFilter(blocked_spotters=frozenset({"BAD1X"}))
    entry = bm.entries()[0]
    assert (entry.freq_hz, entry.spotter) == (14_020_000, "K1AR")
    assert bm.at(14_027_000, ModeGroup.CW, 300) is None


def test_filter_beacons_and_blocked_calls():
    bm = _heard(("K1AR", 14010, "W1AW"), ("W3LPL-#", 14100, "4U1UN", "CW 20 dB 22 WPM NCDXF B"))
    assert _calls(bm, hide_beacons=True) == ["W1AW"]
    assert _calls(bm, blocked_calls=frozenset({"W1AW"})) == ["4U1UN"]
    assert bm.total("20m") == 2


def test_old_reports_expire_one_by_one():
    bm = _heard(("W3LPL-#", 14010, "A1A"), ("K3LR-#", 14010, "A1A"))
    bm.add(parse_spot("DX de K3LR-#: 14010.0 A1A CW 1240Z"), 500.0)
    bm.filter = SpotFilter(min_skimmers=2)
    assert len(bm.entries()) == 1
    assert bm.expire(700.0, 600)  # W3LPL's report is too old; K3LR's isn't
    assert bm.entries() == [] and len(bm) == 1


def test_filter_settings_survive_and_the_master_switch_turns_them_off():
    s = ClusterSettings(
        source="people", dx_continents=["EU"], hide_own_country=True, node_rates={"a.b:1": 40}
    )
    s = ClusterSettings.from_dict(s.to_dict())
    f = s.spot_filter("WW8L")
    assert (f.source, f.dx_continents, f.hide_country) == ("people", {"EU"}, "United States")
    s.filters_on = False
    assert s.spot_filter("WW8L") == SpotFilter(my_call="WW8L")
    bad = ClusterSettings.from_dict(
        {"source": "x", "min_skimmers": 99, "dx_continents": ["EU", "??", 3], "favorites": [1]}
    )
    assert (bad.source, bad.min_skimmers) == ("all", 9)
    assert (bad.dx_continents, bad.favorites) == (["EU"], [])


@pytest.mark.parametrize(
    ("khz", "modes", "radio", "mode"),
    [
        (21085, {CW}, None, Mode.CW),
        (14075, {CW}, None, Mode.CW),
        (1841, {CW}, None, Mode.CW),
        (1860, {CW}, None, Mode.CW),
        (7110, {PHONE}, None, Mode.LSB),
        (7110, {CW, PHONE}, PHONE, Mode.LSB),
        (7080, {CW, PHONE}, CW, Mode.CW),
        (14250, {CW, PHONE}, CW, Mode.USB),
        (14085, {CW, PHONE, DIGITAL}, CW, Mode.RTTY),
        (14075, {DIGITAL}, None, Mode.FT8),
    ],
)
def test_unstated_mode_follows_the_contest(khz, modes, radio, mode):
    hz = khz * 1000
    label = band_for_freq(hz).label
    assert infer_mode(hz, label, "599 tnx", frozenset(modes), radio) == mode
    assert infer_mode(hz, label, "RTTY", frozenset(modes), radio) == Mode.RTTY  # as stated


def test_our_own_call_is_never_shown():
    bm = _bandmap(("W7ABC", 14020), ("W7ABC/P", 14021), ("W7AB", 14022))
    bm.filter = SpotFilter(my_call="W7ABC")
    assert [e.call for e in bm.entries()] == ["W7AB"]
    assert bm.total() == 1


def test_only_pota_is_ignored_without_pota_spots():
    s = ClusterSettings(pota_only=True)
    assert s.spot_filter("WW8L", pota_on=True).pota_only
    assert not s.spot_filter("WW8L", pota_on=False).pota_only


def test_a_cluster_spot_from_the_pota_spotter_keeps_the_park():
    bm = Bandmap()
    park = Park("US-1234")
    spot = PotaSpot(1, "K1ABC", 14_031_000, Mode.CW, "CW", "W1XYZ", "", False, 0, 1800, park)
    bm.set_pota([spot], 100)
    for now in (101, 102):  # a repeat replaces the cluster report, not POTA's
        bm.add(parse_spot("DX de W1XYZ: 14031.2 K1ABC CW 1234Z"), now)
    (entry,) = bm.entries()
    assert entry.park == park and entry.freq_hz == 14_031_200
    assert len(entry.reports) == 2
