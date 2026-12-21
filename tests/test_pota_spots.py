"""POTA's own spot list: parsing untrusted data and living alongside cluster spots."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from partyhams.cluster import parse_spot
from partyhams.cluster.bandmap import Bandmap
from partyhams.cluster.pota_spots import parse_pota_spots
from partyhams.cluster.spot_filter import SpotFilter
from partyhams.core.models import Mode

NOW = datetime(2026, 12, 21, 4, 25, tzinfo=UTC)


def row(spot_id=1, activator="K1ABC", frequency="14044", mode="CW", **extra) -> dict:
    return {
        "spotId": spot_id, "activator": activator, "frequency": frequency, "mode": mode,
        "reference": "US-1234", "name": "Big State Park", "locationDesc": "US-OH",
        "spotTime": "2026-12-21T04:20:00", "spotter": "N9EAT", "comments": "hi",
        "source": "pota.app", "invalid": None, "otherReferences": None, "expire": 1500,
        **extra,
    }  # fmt: skip


def parse(*rows):
    return parse_pota_spots(json.dumps(rows), NOW)


def test_parse():
    spot = parse(row())[0]
    assert (spot.call, spot.freq_hz, spot.mode) == ("K1ABC", 14_044_000, Mode.CW)
    assert (spot.age_s, spot.expires_s) == (300, 1500)
    assert (spot.park.ref, spot.park.state) == ("US-1234", "OH")
    assert parse(row(locationDesc="US-OH,US-WV"))[0].park.state == ""  # could be either
    assert parse(row(locationDesc="JP-AI"))[0].park.state == ""
    assert parse(row(source="RBN"))[0].is_skimmer


@pytest.mark.parametrize(
    "bad",
    [
        {"activator": ""},
        {"activator": "<b>"},
        {"reference": "nowhere"},
        {"frequency": ""},
        {"frequency": "abc"},
        {"frequency": "nan"},
        {"frequency": "-7"},
        {"spotTime": "yesterday"},
        {"spotId": None},
        {"invalid": True},
        {"comments": "QRT thanks all"},
    ],
)
def test_unusable_rows_are_skipped(bad):
    assert [s.call for s in parse(row(**bad), "junk", row(2, "W9XYZ"))] == ["W9XYZ"]


def test_not_the_list_is_an_error():
    for text in ("<html>", "{}"):
        with pytest.raises(ValueError):
            parse_pota_spots(text, NOW)


def test_ssb_gets_a_sideband_and_no_mode_uses_the_band_plan():
    bm = Bandmap()
    rows = [
        row(1, "K1A", "7200", "SSB"), row(2, "K2B", "14250", "SSB"), row(3, "K3C", "14044", "")
    ]  # fmt: skip
    bm.set_pota(parse(*rows), 1000.0)
    assert [(e.call, e.mode) for e in bm.entries()] == [
        ("K1A", Mode.LSB), ("K3C", Mode.CW), ("K2B", Mode.USB)
    ]  # fmt: skip


def test_each_snapshot_replaces_the_last_but_leaves_cluster_spots():
    bm = Bandmap()
    bm.add(parse_spot("DX de W3LPL-#: 14044.1 K1ABC CW 20 dB 0424Z"), 990.0)
    bm.set_pota(parse(row(1), row(2, "W9XYZ", "14050")), 1000.0)
    k1abc = bm.entries()[0]
    assert len(k1abc.reports) == 2 and k1abc.park.ref == "US-1234"
    assert k1abc.freq_hz == 14_044_100  # the cluster heard it more recently
    bm.set_pota([], 1060.0)
    assert [(e.call, e.park) for e in bm.entries()] == [("K1ABC", None)]


def test_pota_spots_last_as_long_as_pota_says():
    bm = Bandmap()
    bm.set_pota(parse(row(expire=1500, spotTime="2026-12-21T03:55:00")), 10_000.0)
    assert not bm.expire(10_100.0, 600)  # half an hour old, but still listed
    assert bm.expire(11_600.0, 600) and len(bm) == 0


def test_pota_filters():
    bm = Bandmap()
    bm.add(parse_spot("DX de K1AR: 14020.0 DL1AA CW 0424Z"), 990.0)
    rows = [row(1), row(2, "W9XYZ", "14050", locationDesc="US-WI"),
            row(3, "JA1AA", "14060", locationDesc="JP-TK", source="RBN")]  # fmt: skip
    bm.set_pota(parse(*rows), 1000.0)

    def calls(**kw):
        bm.filter = SpotFilter(**kw)
        return [e.call for e in bm.entries()]

    assert calls(pota_only=True) == ["K1ABC", "W9XYZ", "JA1AA"]
    assert calls(pota_locations=frozenset({"OH"})) == ["DL1AA", "K1ABC"]
    assert calls(pota_only=True, pota_locations=frozenset({"US"})) == ["K1ABC", "W9XYZ"]
    assert "JA1AA" in calls(min_skimmers=3)  # POTA has already vouched for it


def test_a_removed_station_stays_away_until_spotted_again():
    bm = Bandmap()
    bm.set_pota(parse(row(1), row(2, "W9XYZ", "14050")), 1000.0)
    bm.remove(bm.entries()[0])
    bm.set_pota(parse(row(1), row(2, "W9XYZ", "14050")), 1060.0)
    assert [e.call for e in bm.entries()] == ["W9XYZ"]
    bm.set_pota(parse(row(7), row(2, "W9XYZ", "14050")), 1120.0)
    assert [e.call for e in bm.entries()] == ["K1ABC", "W9XYZ"]
