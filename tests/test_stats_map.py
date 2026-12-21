"""Map panels: where a QSO is, what each map counts, and the widget that draws it."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from partyhams.app.session import build_session  # noqa: E402
from partyhams.contest.sections import ARRL_SECTIONS  # noqa: E402
from partyhams.core import cty  # noqa: E402
from partyhams.core.models import QSO, Mode  # noqa: E402
from partyhams.stats import Dashboard, Dataset, PanelSpec, StatsSettings  # noqa: E402
from partyhams.stats.geo import (  # noqa: E402
    SECTIONS,
    atlas,
    continents,
    grid_position,
    place_of,
    position,
    region_code,
)
from partyhams.stats.maps import color_steps, compute_map, step_of  # noqa: E402

T0 = datetime(2026, 6, 27, 18, 0, tzinfo=UTC)
NOW = T0.timestamp() + 3600


def qso(n, call, op="AA1A", **exchange) -> QSO:
    return QSO(
        uuid=f"{n:04}", station_id="s1", operator=op, call=call, freq_hz=14_040_000,
        timestamp=T0 + timedelta(minutes=n), mode=Mode.CW, exchange_rcvd=exchange,
    )  # fmt: skip


LOG = [
    qso(0, "K1A", section="EMA"), qso(1, "K1B", section="WMA"), qso(2, "K1C", section="EMA"),
    qso(3, "W8D", section="OH", op="BB2B"), qso(4, "KL7E", section="AK"),
    qso(5, "KH6F", section="PAC"), qso(6, "VE3G", section="ONE"), qso(7, "KP4H", section="PR"),
    qso(8, "DL1I", section="DX"), qso(9, "ZB2J", section="DX"), qso(10, "W1K"),
    qso(11, "W1L/MM", section="DX"),
]  # fmt: skip


def dataset(log=LOG) -> Dataset:
    session = _session()
    data = Dataset()
    data.update(log, session.contest, session.config)
    return data


def _session():
    return build_session(
        contest_id="arrl-field-day", my_call="W7PH", sent_exchange={"class": "3A", "section": "OR"},
        network=None, hunters_db=None,
    )  # fmt: skip


def counts(view, area="", data=None, **kw):
    spec = PanelSpec(chart="map", map_view=view, map_area=area, **kw.pop("spec", {}))
    result = compute_map(data or dataset(), spec, now=NOW, **kw)
    return result, {row.key: row.total for row in result.areas.rows}


# --- places ----------------------------------------------------------------- #
def _inside(lat, lon, rings) -> bool:
    hit = False
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, (*ring[1:], ring[0]), strict=True):
            if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
                hit = not hit
    return hit


def test_every_section_has_a_place_and_its_dot_is_in_its_state():
    no_state = {s for s in ARRL_SECTIONS if not region_code(s)}
    assert no_state == {"DX", "PR", "VI", "TER"}
    for section, (region, lat, lon) in SECTIONS.items():
        assert section in ARRL_SECTIONS
        assert _inside(lat, lon, atlas().regions[region].rings), section


def test_every_entity_can_be_put_on_the_map():
    lands = atlas().lands
    for info in cty.bundled_table().entities():
        key = atlas().entities.get(info.entity, f"@{info.entity}")
        assert key.startswith("@") or key in lands
        assert position(key) is not None, info.entity
    assert cty.lookup("K1A").lon < 0 < cty.lookup("DL1A").lon  # east is positive


@pytest.mark.parametrize(
    "call,exchange,land,region,spot",
    [
        ("K1A", {"section": "EMA"}, "USA", "US-MA", "EMA"),
        ("K1A", {"section": "OH"}, "USA", "US-OH", ""),
        ("K1A", {"state": "US-OH"}, "USA", "US-OH", ""),
        ("K1A", {"spc": "ON"}, "CAN", "CA-ON", ""),  # a K call operating from Canada
        ("K1A", {}, "USA", "", ""),  # a call alone doesn't say which state
        ("K1A", {"section": "PAC"}, "USA:Hawaii", "US-HI", ""),
        ("KL7XYZ", {}, "USA:Alaska", "US-AK", ""),
        ("VY1A", {"section": "TER"}, "CAN", "CA-YT", ""),
        ("KP4A", {"section": "PR"}, "PRI", "", ""),
        ("I2A", {"prov": "MI"}, "ITA", "", ""),  # Milan, not Michigan
        ("IS0A", {}, "ITA:Sardinia", "", ""),
        ("ZB2A", {}, "@Gibraltar", "", ""),
        ("K1A", {"grid": "FN42"}, "USA", "", "FN42"),
        ("K1A/MM", {}, "", "", ""),
        ("KH2ABC", {"section": "SV"}, "USA", "US-CA", "SV"),  # Guam calls on the mainland…
        ("KH2ABC", {"section": "PAC"}, "GUM", "", ""),  # …and at home
        ("KG4ABC", {"section": "VA"}, "USA", "US-VA", ""),
    ],
)
def test_place_of(call, exchange, land, region, spot):
    place = place_of(qso(0, call, **exchange))
    assert (place.land, place.region, place.spot) == (land, region, spot)


def test_grid_squares():
    assert grid_position("DN71") == (41.5, -105.0)
    assert grid_position("FN42aa") == pytest.approx((42.02, -71.96), abs=0.01)
    assert grid_position("nope") is None and grid_position("") is None


def test_continents_of_lands():
    assert continents()["RUS"].split() == ["EU", "AS"]
    assert continents()["US-HI"] == "OC" and continents()["CA-ON"] == "NA"


# --- what each map counts --------------------------------------------------- #
def test_world():
    result, got = counts("world")
    assert got == {
        "USA": 5, "USA:Alaska": 1, "USA:Hawaii": 1, "CAN": 1, "PRI": 1, "DEU": 1, "@Gibraltar": 1,
    }  # fmt: skip
    assert result.unplaced == 1  # the maritime mobile
    assert result.areas.total == len(LOG)


def test_continent_counts_only_its_own_and_picks_the_busiest():
    result, got = counts("continent")
    assert result.area == "NA"
    assert got == {"US-MA": 3, "US-OH": 1, "US-AK": 1, "CA-ON": 1, "PRI": 1}
    assert result.areas.total == 8 and result.unplaced == 1  # no state sent
    europe, got = counts("continent", "EU")
    assert got == {"DEU": 1, "@Gibraltar": 1} and europe.areas.total == 2


def test_continent_is_where_they_are_not_where_the_call_is_from():
    data = dataset([qso(0, "KH6ABC", section="CO"), qso(1, "K1ABC", section="PAC")])
    assert counts("continent", "NA", data)[1] == {"US-CO": 1}
    assert counts("continent", "OC", data)[1] == {"US-HI": 1}


def test_far_off_parts_of_a_country_have_maps_of_their_own():
    from partyhams.stats.geo import country_of

    assert country_of("FRA:French Guiana") == "FRA:French Guiana"
    assert country_of("FRA:Corsica") == "FRA" and country_of("MYS:West Malaysia") == "MYS"
    assert country_of("USA:Alaska") == country_of("US-HI") == "USA"  # those have insets
    data = dataset([qso(0, "FY5AB", section="DX"), qso(1, "F5ABC", section="DX")])
    assert counts("country", "FRA", data)[0].areas.total == 1
    result, got = counts("country", "FRA:French Guiana", data)
    assert got == {"FRA:French Guiana": 1} and result.area_name == "French Guiana"


def test_grid_squares_on_the_map_are_not_called_missing():
    data = dataset([qso(0, "K1A", grid="FN42"), qso(1, "K1B", grid="DN71"), qso(2, "K1C")])
    result, _got = counts("country", "USA", data)
    assert {row.key for row in result.spots.rows} == {"FN42", "DN71"}
    assert result.unplaced == 1  # only the one who sent nothing
    assert counts("continent", "NA", data)[0].unplaced == 3  # no circles on that map


def test_country_adds_sections_within_a_state():
    result, got = counts("country", "USA", spec={"split": "operator"})
    assert got == {"US-MA": 3, "US-OH": 1, "US-AK": 1, "US-HI": 1}
    assert {r.key: r.total for r in result.spots.rows} == {"EMA": 2, "WMA": 1}
    assert [c.key for c in result.areas.columns] == ["AA1A", "BB2B"]


def test_filters_narrow_the_map_and_never_widen_it():
    _result, got = counts("country", "USA", filters={"operator": ["BB2B"]})
    assert got == {"US-OH": 1}
    # Filtered to Germany, North America is empty, not unfiltered.
    result, got = counts("continent", "NA", filters={"continent": ["EU"]})
    assert got == {} and result.message == "No QSOs match the filters."


def test_empty_logs_and_impossible_maps_say_so():
    result, _got = counts("country", data=dataset([]))
    assert result.area == "USA" and result.message == "No QSOs in this log yet."
    result, _got = counts("world", spec={"measure": "hours"})
    assert "can't be counted" in result.message
    result, _got = counts("world", spec={"split": "time"})
    assert result.message
    assert counts("country", "NOPE")[0].area == "USA"  # saved from an older map file


def test_shades_spread_over_lopsided_logs():
    steps = color_steps([1169, 51, 6, 3, 1])
    assert steps == sorted(set(steps)) and steps[0] == 1 and 3 <= len(steps) <= 5
    shades = [step_of(v, steps) for v in (1, 51, 1169)]
    assert shades[0] == 0 and shades[0] < shades[1] < shades[2] == len(steps) - 1
    assert color_steps([]) == [] and color_steps([7, 7]) == [7]


# --- the panel -------------------------------------------------------------- #
@pytest.fixture
def window():
    from PySide6.QtWidgets import QApplication

    from partyhams.ui.stats_window import StatisticsWindow

    QApplication.instance() or QApplication([])
    session = _session()
    for q in LOG:
        session.engine.log.apply(q)
    board = Dashboard("Map", panels=[PanelSpec(chart="map", width=4, height=4, split="operator")])
    w = StatisticsWindow(StatsSettings([board]))
    w.set_session(session)
    w.resize(1000, 700)
    w.show()
    QApplication.processEvents()
    yield w
    w.shut_down()


def _pump() -> None:
    from PySide6.QtWidgets import QApplication

    for _ in range(3):
        QApplication.processEvents()


def test_the_switch_changes_the_map_and_is_saved(window):
    saved = []
    window.on_change_settings = lambda s: saved.append(s.to_dict())
    panel = window._panels[0]
    panel.map._buttons["country"].click()
    _pump()
    assert panel.map.canvas.result.area == "USA"
    assert panel._title.text() == "QSOs in United States"
    panel.map._area_picked(panel.map._area.findData("CAN"))
    _pump()
    assert panel.map.canvas.result.area_name == "Canada"
    spec = saved[-1]["dashboards"][0]["panels"][0]
    assert (spec["map_view"], spec["map_area"]) == ("country", "CAN")
    assert PanelSpec.from_dict(spec) == panel.spec


@pytest.mark.parametrize("view,area", [("world", ""), ("country", "USA")] + [
    ("continent", c) for c in ("NA", "SA", "EU", "AF", "AS", "OC", "AN")
] + [("country", c) for c in ("CAN", "FRA", "RUS", "FJI", "MCO", "ATA")])  # fmt: skip
def test_every_map_draws(window, view, area):
    if area not in ("", "MCO"):  # Monaco is too small to have an outline
        assert view == "continent" or area in atlas().countries()
    window._panels[0].map._choose(view, area)
    _pump()
    assert not window._panels[0].map.canvas.grab().isNull()


def test_pointing_and_clicking(window):
    from PySide6.QtCore import QPointF

    canvas = window._panels[0].map.canvas
    canvas.grab()
    frame, to_screen = canvas._drawn[0]
    texas = to_screen.map(QPointF(*frame.project(-99, 31)))
    dim, key, row = canvas.place_at(texas)
    assert (dim, key, row.total) == ("land", "USA", 5)
    assert "Click for the map of United States" in canvas.tip(key, row)
    assert "BB2B: 1" in canvas.tip(key, row)
    brazil = to_screen.map(QPointF(*frame.project(-52, -10)))
    _dim, key, row = canvas.place_at(brazil)
    assert row is None and "None worked" in canvas.tip(key, row)
    window._panels[0].map.on_filter("land", "USA")
    _pump()
    assert window.filters == {"land": ["USA"]}
    assert window._chips.itemAt(0).widget().text().startswith("Place: United States")


def _at(canvas, lon, lat):
    from PySide6.QtCore import QPointF

    canvas.grab()
    frame, to_screen = canvas._drawn[0]
    return to_screen.map(QPointF(*frame.project(lon, lat)))


def test_clicking_a_country_opens_its_map(window):
    panel = window._panels[0]
    canvas = panel.map.canvas
    canvas.click(_at(canvas, -52, -10))  # Brazil, though none was worked
    _pump()
    assert (panel.spec.map_view, panel.spec.map_area) == ("country", "BRA")
    assert window.filters == {}
    panel.map._choose("continent", "NA")
    _pump()
    canvas.click(_at(canvas, -83, 40.3))  # Ohio
    _pump()
    assert (panel.spec.map_view, panel.spec.map_area) == ("country", "USA")
    canvas.click(_at(canvas, -83, 40.3))  # there already, so now it's Ohio's details
    _pump()
    assert canvas.selected == ("unit", "US-OH") and panel.spec.map_area == "USA"


def test_a_place_without_a_map_shows_its_details(window):
    panel = window._panels[0]
    canvas = panel.map.canvas
    canvas.click(_at(canvas, -5.35, 36.15))  # Gibraltar is only a dot
    _pump()
    assert canvas.selected == ("land", "@Gibraltar") and panel.map.details.isVisible()
    assert panel.spec.map_view == "world" and window.filters == {}


def _bars(chart) -> dict:
    return {row.key: row.total for row in chart.result.rows}


def test_clicking_a_state_shows_its_modes_and_operators(window):
    ft8 = qso(20, "K8X", op="CC3C", section="OH")
    ft8.mode, ft8.freq_hz = Mode.FT8, 14_074_000
    window.session.engine.log.apply(ft8)
    panel = window._panels[0]
    panel.map._choose("country", "USA")
    _pump()
    canvas, details = panel.map.canvas, panel.map.details
    assert not details.isVisible()
    canvas.click(_at(canvas, -83, 40.3))
    _pump()
    assert details.title.text() == "Ohio: 2 QSOs"
    assert _bars(details.by_mode) == {"CW": 1, "FT8": 1}
    assert _bars(details.by_operator) == {"BB2B": 1, "CC3C": 1}
    assert [c.label for c in details.by_operator.result.columns] == ["CW", "Digital"]
    assert window.filters == {} and len(canvas._rows) > 1  # the rest of the map stays

    window.session.engine.log.apply(qso(21, "K8Y", op="BB2B", section="OH"))
    window.refresh()
    assert details.title.text() == "Ohio: 3 QSOs"  # live

    canvas.click(_at(canvas, -83, 40.3))
    _pump()
    assert not details.isVisible() and canvas.selected is None


def test_details_of_circles_unworked_states_and_another_map(window):
    panel = window._panels[0]
    panel.map._choose("country", "USA")
    _pump()
    canvas, details = panel.map.canvas, panel.map.details
    canvas.grab()
    canvas.click(next(s.center for s in canvas._spots if s.row.key == "EMA"))
    _pump()
    assert details.title.text() == "Eastern Massachusetts (EMA section): 2 QSOs"
    canvas.click(_at(canvas, -99, 31))
    _pump()
    assert details.title.text() == "Texas: 0 QSOs" and not details.filter_btn.isEnabled()
    assert not canvas.grab().isNull()
    panel.map._choose("world", "")
    _pump()
    assert not details.isVisible()


def test_opening_details_makes_room_for_them(window):
    window.settings.dashboards[0].panels = [
        PanelSpec(chart="map", map_view="country", width=4, height=2),
        PanelSpec(group="region", height=4),
    ]
    window._show_board()
    _pump()
    panel = window._panels[0]
    before = panel.height()
    panel.map._picked("unit", "US-OH")
    _pump()
    assert panel.map.canvas.height() >= 320 and panel.height() > before
    view, details = window._scroll.viewport(), panel.map.details
    bottom = details.mapTo(view, details.rect().bottomLeft()).y()
    assert 0 < bottom <= view.height()  # scrolled into sight
    panel.map._picked("unit", "US-OH")
    _pump()
    _pump()  # shrinking back takes the layout another pass
    assert panel.height() == before


def test_alaska_and_hawaii_are_only_in_their_insets():
    from partyhams.ui.stats_map import frames

    main, alaska, hawaii = frames("country", "USA")
    assert not {"US-AK", "US-HI"} & set(main.paths) and "US-OH" in main.paths
    assert set(alaska.paths) == {"US-AK"} and set(hawaii.paths) == {"US-HI"}


def test_details_can_filter_the_dashboard(window):
    panel = window._panels[0]
    panel.map._choose("country", "USA")
    _pump()
    details = panel.map.details
    panel.map._picked("unit", "US-OH")
    details.filter_btn.click()
    _pump()
    assert window.filters == {"unit": ["US-OH"]}
    assert details.filter_btn.text() == "Remove Filter" and details.isVisible()
    panel.map._picked("unit", "US-MA")  # filtered out, so nothing to count
    assert details.title.text() == "Massachusetts: 0 QSOs"
    panel.map._picked("unit", "US-OH")
    details.filter_btn.click()
    _pump()
    assert window.filters == {}


def _show(window, log, **spec):
    """Put ``log`` in the window and draw its map."""
    window.session.wipe_log()
    for q in log:
        window.session.engine.log.apply(q)
    panel = window._panels[0]
    panel._set(map_view="country", map_area="USA", **spec)
    window.refresh()
    canvas = panel.map.canvas
    canvas.grab()
    return canvas


def test_double_clicking_only_opens_the_map(window):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    canvas = window._panels[0].map.canvas
    at = canvas.mapTo(window, _at(canvas, -98, 39).toPoint())
    left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    log = [qso(n, f"K{n}A", section=s) for n, s in enumerate(("KS", "NE", "CO", "NV", "UT", "MO"))]
    for q in log:
        window.session.engine.log.apply(q)
    window.refresh()
    QTest.mouseClick(window.windowHandle(), left, none, at)
    _pump()
    canvas.grab()
    QTest.mouseDClick(window.windowHandle(), left, none, at)
    _pump()
    assert window._panels[0].spec.map_area == "USA" and window.filters == {}


def test_circle_tooltip_follows_an_edited_qso(window):
    from dataclasses import replace

    log = [qso(0, "K1A", section="EMA"), qso(1, "K1B", section="WMA")]
    canvas = _show(window, log, split="mode_group")
    center = next(s.center for s in canvas._spots if s.row.key == "WMA")
    edited = replace(log[1], mode=Mode.USB, freq_hz=14_250_000, lamport=9)
    window.session.engine.log.apply(edited)
    window.refresh()
    canvas.grab()
    _dim, key, row = canvas.place_at(center)
    assert key == "WMA" and "Phone: 1" in canvas.tip(key, row, spot=True)


def test_alaska_and_hawaii_grids_go_in_their_insets(window):
    canvas = _show(window, [qso(0, "KL7A", grid="BP51"), qso(1, "KH6A", grid="BL11")])
    boxes = [to_screen.mapRect(frame.bounds) for frame, to_screen in canvas._drawn[1:]]
    spots = {s.row.key: s.center for s in canvas._spots if s.dim == "spot"}
    assert boxes[0].contains(spots["BP51"]) and boxes[1].contains(spots["BL11"])


def test_hundreds_of_grid_squares_are_not_named(window):
    grids = [f"{field}{n:02}" for field in ("DN", "EN", "DM", "EM") for n in range(0, 100, 4)]
    canvas = _show(window, [qso(n, f"K1A{n}", grid=g) for n, g in enumerate(grids)])
    assert len(canvas._spots) > 60
    assert not {label.lines[0] for label in canvas._labels} & set(grids)


def test_circles_are_named(window):
    window.resize(1200, 900)
    window._panels[0].map._choose("country", "USA")
    _pump()
    canvas = window._panels[0].map.canvas
    canvas.grab()
    assert {"EMA", "WMA"} <= {label.lines[0] for label in canvas._labels}
    spot = next(s for s in canvas._spots if s.row.key == "EMA")
    assert "Eastern Massachusetts (EMA section)" in canvas.tip("EMA", spot.row, spot=True)


def test_every_divided_section_has_a_name():
    from partyhams.stats.geo import SECTION_NAMES

    assert set(SECTION_NAMES) == set(SECTIONS)


def test_finding_room_inside_an_outline():
    from partyhams.stats.labels import Interior

    # An L: a wide foot, with a narrow upright on the left.
    shape = Interior([[(0, 0), (20, 0), (20, 80), (100, 80), (100, 100), (0, 100)]])
    x, y = shape.find(60, 10, (50, 0))
    assert 30 <= x <= 70 and 84 <= y <= 96  # only the foot is wide enough
    x, y = shape.find(10, 10, (10, 20))
    assert abs(x - 10) < 1 and abs(y - 20) < 4  # where it was wanted
    assert shape.find(60, 30, (50, 50)) is None and shape.find(200, 1, (0, 0)) is None
    x, _y = shape.find(30, 10, (50, 90), avoid=[(30, 70, 70, 100)])
    assert x + 15 <= 30 or x - 15 >= 70
    hole = Interior(
        [[(0, 0), (90, 0), (90, 90), (0, 90)], [(10, 10), (80, 10), (80, 80), (10, 80)]]
    )
    assert hole.find(40, 40, (45, 45)) is None


@pytest.mark.parametrize("view", ["world", "continent", "country"])
def test_every_worked_place_has_its_number(window, view):
    window.resize(1200, 900)
    window._panels[0].map._choose(view, "")
    _pump()
    canvas = window._panels[0].map.canvas
    canvas.grab()
    numbers = [
        label.lines[-1].split()[-1] for label in canvas._labels if label.lines[-1][-1:].isdigit()
    ]
    worked = [f"{row.total:.0f}" for row in canvas.result.areas.rows]
    assert sorted(numbers) == sorted(worked) and worked
    if view == "country":
        assert sorted(spot.text for spot in canvas._spots) == ["1", "2"]  # WMA and EMA


def test_numbers_follow_the_log(window):
    canvas = window._panels[0].map.canvas
    canvas.grab()
    assert "5" in {label.lines[-1] for label in canvas._labels}
    placed = canvas._labels
    window.refresh()
    canvas.grab()
    assert canvas._labels is placed  # nothing changed, so nothing was laid out again
    window.session.engine.log.apply(qso(20, "K1NEW", section="OH"))
    window.refresh()
    canvas.grab()
    assert "6" in {label.lines[-1] for label in canvas._labels}


def test_editor_offers_the_map_choices(window):
    window.add_panel()
    editor = window._dialog
    editor._chart.setCurrentIndex(editor._chart.findData("map"))
    assert not editor._form.isRowVisible(editor._group)
    assert not editor._form.isRowVisible(editor._map_area)
    editor._map_view.setCurrentIndex(editor._map_view.findData("continent"))
    assert editor._form.isRowVisible(editor._map_area)
    editor._map_area.setCurrentIndex(editor._map_area.findData("EU"))
    editor.accept()
    _pump()
    added = window.board.panels[-1]
    assert (added.chart, added.map_view, added.map_area) == ("map", "continent", "EU")


def test_editor_saves_a_map_split_by_operator(window):
    window.add_panel()
    editor = window._dialog
    editor._chart.setCurrentIndex(editor._chart.findData("map"))
    editor._split.setCurrentIndex(editor._split.findData("operator"))
    assert editor._ok.isEnabled()  # the hidden "Grouped by" is Operator too
    editor._measure.setCurrentIndex(editor._measure.findData("hours"))
    assert not editor._ok.isEnabled() and editor._preview._result.message
    editor.reject()


def test_a_starter_dashboard_can_be_added_by_itself(window):
    names = [b.name for b in window.settings.dashboards]
    window.add_starter(4)
    assert [b.name for b in window.settings.dashboards] == [*names, "Map"]
