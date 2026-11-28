"""Home Assistant bus events for automations (like the F1 integrations).

Events fired (all carry ``class`` where applicable):

* ``euromoto_race_result``        – a new race result was published
* ``euromoto_session_result``     – a new session result (FP/Q/Superpole/Warm-up/Race)
* ``euromoto_leader_changed``     – championship leader changed
* ``euromoto_live_session_started`` / ``euromoto_live_session_finished``
* ``euromoto_live_flag``          – live flag changed (green/yellow/red/finish/…)
* ``euromoto_live_leader_changed``– P1 changed in the running session

Data events are only fired on changes between two refreshes, never for what
is already there when Home Assistant starts.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant

if TYPE_CHECKING:
    from .coordinator import EuroMotoData
    from .livetiming import LiveTimingState

_LOGGER = logging.getLogger(__name__)

EVENT_RACE_RESULT = "euromoto_race_result"
EVENT_SESSION_RESULT = "euromoto_session_result"
EVENT_LEADER_CHANGED = "euromoto_leader_changed"
EVENT_LIVE_SESSION_STARTED = "euromoto_live_session_started"
EVENT_LIVE_SESSION_FINISHED = "euromoto_live_session_finished"
EVENT_LIVE_FLAG = "euromoto_live_flag"
EVENT_LIVE_LEADER_CHANGED = "euromoto_live_leader_changed"


def _session_key(s: dict[str, Any] | None) -> tuple | None:
    if not s:
        return None
    return (s.get("season"), s.get("round"), s.get("session_key") or s.get("session"), s.get("pdf_url"))


def _podium(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"pos": r.get("pos"), "number": r.get("number"), "name": r.get("name")}
        for r in rows if r.get("pos") in (1, 2, 3)
    ]


def fire_data_events(hass: HomeAssistant, prev: EuroMotoData, new: EuroMotoData) -> None:
    for cls, races in new.race_results.items():
        old = prev.race_results.get(cls, {})
        for race, res in races.items():
            if _session_key(old.get(race)) == _session_key(res):
                continue
            rows = res.get("rows") or []
            hass.bus.async_fire(EVENT_RACE_RESULT, {
                "class": cls,
                "race": race,
                "event": res.get("event"),
                "round": res.get("round"),
                "season": res.get("season"),
                "winner": rows[0].get("name") if rows else None,
                "winner_number": rows[0].get("number") if rows else None,
                "podium": _podium(rows),
                "fastest_lap": res.get("fastest_lap"),
                "numbers_finished": [r.get("number") for r in rows if r.get("pos")],
            })

    for cls, sess in new.latest_session.items():
        if _session_key(prev.latest_session.get(cls)) == _session_key(sess):
            continue
        rows = sess.get("rows") or []
        hass.bus.async_fire(EVENT_SESSION_RESULT, {
            "class": cls,
            "session": sess.get("session_label"),
            "session_key": sess.get("session_key"),
            "event": sess.get("event"),
            "round": sess.get("round"),
            "top3": _podium(rows),
        })

    for cls, rows in new.standings.items():
        old_rows = prev.standings.get(cls) or []
        if not rows or not old_rows:
            continue
        if new.standings_season.get(cls) != prev.standings_season.get(cls):
            continue  # season switch, not a lead change
        if rows[0].get("number") != old_rows[0].get("number"):
            hass.bus.async_fire(EVENT_LEADER_CHANGED, {
                "class": cls,
                "new_leader": rows[0].get("name"),
                "new_leader_number": rows[0].get("number"),
                "previous_leader": old_rows[0].get("name"),
                "points": rows[0].get("points"),
            })


def fire_live_events(
    hass: HomeAssistant, prev: LiveTimingState | None, new: LiveTimingState
) -> None:
    old_flag = prev.session.flag if prev else "unknown"
    old_name = prev.session.name if prev else ""
    s = new.session
    base = {"session": s.name, "class": s.group, "event": s.event, "track": s.track}

    if s.flag != old_flag and s.flag not in ("unknown", ""):
        hass.bus.async_fire(EVENT_LIVE_FLAG, {**base, "flag": s.flag, "previous_flag": old_flag})
        if s.flag == "green" and old_flag in ("stop", "unknown", "finish", "warmup", ""):
            hass.bus.async_fire(EVENT_LIVE_SESSION_STARTED, base)
        if s.flag == "finish":
            top = new.rows[:3]
            hass.bus.async_fire(EVENT_LIVE_SESSION_FINISHED, {
                **base,
                "top3": [{"pos": r.position, "number": r.number, "name": r.name} for r in top],
            })
    elif s.name and old_name and s.name != old_name:
        hass.bus.async_fire(EVENT_LIVE_FLAG, {**base, "flag": s.flag, "previous_flag": old_flag})

    old_leader = prev.rows[0].number if prev and prev.rows else None
    new_leader = new.rows[0].number if new.rows else None
    if new_leader and old_leader and new_leader != old_leader and s.name == old_name:
        hass.bus.async_fire(EVENT_LIVE_LEADER_CHANGED, {
            **base,
            "new_leader": new.rows[0].name,
            "new_leader_number": new_leader,
            "previous_leader_number": old_leader,
        })
