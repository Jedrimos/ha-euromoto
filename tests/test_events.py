"""HA bus events fired on data changes."""
from __future__ import annotations

from unittest.mock import MagicMock

from custom_components.euromoto.coordinator import EuroMotoData
from custom_components.euromoto.events import fire_data_events, fire_live_events
from custom_components.euromoto.livetiming import LiveRow, LiveTimingState


def _hass():
    h = MagicMock()
    h.bus.async_fire = MagicMock()
    return h


def _fired(h):
    return {c.args[0]: c.args[1] for c in h.bus.async_fire.call_args_list}


def _race(pdf="a.pdf"):
    return {"season": 2027, "round": 1, "event": "Oschersleben", "pdf_url": pdf,
            "rows": [{"pos": 1, "number": 28, "name": "A"}, {"pos": 2, "number": 23, "name": "B"},
                     {"pos": 3, "number": 1, "name": "C"}]}


def test_new_race_result_fires_once():
    h = _hass()
    prev = EuroMotoData()
    new = EuroMotoData(race_results={"Superbike": {"race1": _race()}})
    fire_data_events(h, prev, new)
    ev = _fired(h)["euromoto_race_result"]
    assert ev["winner"] == "A" and ev["class"] == "Superbike" and len(ev["podium"]) == 3
    h2 = _hass()
    fire_data_events(h2, new, new)  # unchanged → nothing
    assert not h2.bus.async_fire.called


def test_amended_result_fires_again():
    h = _hass()
    prev = EuroMotoData(race_results={"Superbike": {"race1": _race("a.pdf")}})
    new = EuroMotoData(race_results={"Superbike": {"race1": _race("a-amended.pdf")}})
    fire_data_events(h, prev, new)
    assert "euromoto_race_result" in _fired(h)


def test_leader_change_but_not_on_season_switch():
    rows_a = [{"number": 1, "name": "A", "points": 50}]
    rows_b = [{"number": 2, "name": "B", "points": 55}]
    h = _hass()
    fire_data_events(
        h,
        EuroMotoData(standings={"Superbike": rows_a}, standings_season={"Superbike": 2027}),
        EuroMotoData(standings={"Superbike": rows_b}, standings_season={"Superbike": 2027}),
    )
    assert _fired(h)["euromoto_leader_changed"]["new_leader"] == "B"
    h = _hass()
    fire_data_events(
        h,
        EuroMotoData(standings={"Superbike": rows_a}, standings_season={"Superbike": 2026}),
        EuroMotoData(standings={"Superbike": rows_b}, standings_season={"Superbike": 2027}),
    )
    assert "euromoto_leader_changed" not in _fired(h)


def test_live_events():
    prev = LiveTimingState()
    prev.session.flag = "stop"
    prev.session.name = "Race 1"
    new = LiveTimingState()
    new.session.flag = "green"
    new.session.name = "Race 1"
    h = _hass()
    fire_live_events(h, prev, new)
    fired = _fired(h)
    assert fired["euromoto_live_flag"]["flag"] == "green"
    assert "euromoto_live_session_started" in fired

    prev2 = LiveTimingState(rows=[LiveRow(position=1, number="28", name="A")])
    prev2.session.flag = "green"
    prev2.session.name = "Race 1"
    new2 = LiveTimingState(rows=[LiveRow(position=1, number="23", name="B")])
    new2.session.flag = "red"
    new2.session.name = "Race 1"
    h = _hass()
    fire_live_events(h, prev2, new2)
    fired = _fired(h)
    assert fired["euromoto_live_flag"]["flag"] == "red"
    assert fired["euromoto_live_leader_changed"]["new_leader_number"] == "23"
