"""Sensor platform for the IDM (2026: Euro Moto) integration."""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_CLASSES,
    CONF_FAVORITE_RIDERS,
    CLASS_SUPERBIKE,
    CLASS_SUPERSPORT,
    CLASS_SPORTBIKE,
    DAY_MAP,
    DOMAIN,
    DRIVER_SENSOR_COUNT,
    LIVETIMING_URL,
    LIVESTREAM_URL,
    NATION_FLAGS,
    TICKETS_URL,
)
from .coordinator import EuroMotoCoordinator, EuroMotoData
from .scraper import TrackEvent
from .util import now_local, series_name, today_local

_LOGGER = logging.getLogger(__name__)

_DEVICE_INFO = DeviceInfo(
    identifiers={(DOMAIN, "euromoto")},
    name="IDM",
)

_CLASS_SHORT = {
    CLASS_SUPERBIKE: "sbk",
    CLASS_SUPERSPORT: "ssp",
    CLASS_SPORTBIKE: "spb",
}


def _flag(nation: str | None) -> str:
    if not nation:
        return ""
    return NATION_FLAGS.get(nation.upper(), "")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: EuroMotoCoordinator = hass.data[DOMAIN][entry.entry_id]
    enabled_classes: list[str] = entry.options.get(
        CONF_CLASSES, entry.data.get(CONF_CLASSES, [CLASS_SUPERBIKE, CLASS_SUPERSPORT])
    )
    favorite_riders: list[int] = entry.options.get(
        CONF_FAVORITE_RIDERS, entry.data.get(CONF_FAVORITE_RIDERS, [])
    )

    entities: list[SensorEntity] = [
        NextEventSensor(coordinator),
        SeasonCalendarSensor(coordinator),
        RaceWeekendSensor(coordinator),
        WeekendScheduleSensor(coordinator),
        SessionCountdownSensor(coordinator),
    ]
    for cls in enabled_classes:
        entities.append(StandingsSensor(coordinator, cls))
        entities.append(StartingGridSensor(coordinator, cls))
        entities.append(AllRidersSensor(coordinator, cls))
        entities.append(RaceResultSensor(coordinator, cls, "race1"))
        entities.append(RaceResultSensor(coordinator, cls, "race2"))
        entities.append(QualifyingSensor(coordinator, cls))
        entities.append(LatestSessionSensor(coordinator, cls))
        for pos in range(1, DRIVER_SENSOR_COUNT + 1):
            entities.append(DriverPositionSensor(coordinator, cls, pos))

    for number in favorite_riders:
        entities.append(FavoriteRiderSensor(coordinator, number, enabled_classes))

    entities.append(LiveFlagSensor(coordinator))
    entities.append(LiveSessionSensor(coordinator))
    entities.append(LiveLeaderboardSensor(coordinator))
    entities.append(LiveIncidentsSensor(coordinator))

    async_add_entities(entities)


def _event_status(event: TrackEvent) -> str:
    today = today_local()
    start = event.date_start.date()
    end = event.date_end.date()
    if end < today:
        return "completed"
    if start <= today <= end:
        return "live"
    return "upcoming"


def _next_event(data: EuroMotoData) -> TrackEvent | None:
    today = today_local()
    upcoming = [e for e in data.calendar if e.date_end.date() >= today]
    return upcoming[0] if upcoming else None


class _EuroMotoSensor(CoordinatorEntity[EuroMotoCoordinator], SensorEntity):
    _attr_should_poll = False
    _attr_device_info = _DEVICE_INFO

    def __init__(self, coordinator: EuroMotoCoordinator, unique_suffix: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"euromoto_{unique_suffix}"
        self.entity_id = f"sensor.euromoto_{unique_suffix}"


# ---------------------------------------------------------------------------
# Next Event
# ---------------------------------------------------------------------------

class NextEventSensor(_EuroMotoSensor):
    _attr_icon = "mdi:racing-helmet"
    _attr_name = "IDM Next Event"

    def __init__(self, coordinator: EuroMotoCoordinator) -> None:
        super().__init__(coordinator, "next_event")

    @property
    def native_value(self) -> str | None:
        event = _next_event(self.coordinator.data)
        return event.name if event else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        event = _next_event(self.coordinator.data)
        if not event:
            return {}
        today = today_local()
        start = event.date_start.date()
        end = event.date_end.date()
        days_until = max(0, (start - today).days)
        is_race_weekend = start <= today <= end

        details = event.details or {}

        def _num(key: str) -> int | float | None:
            v = details.get(key)
            if v is None:
                return None
            try:
                return float(str(v).replace(",", ".").split()[0])
            except (ValueError, TypeError):
                return None

        country = event.country
        return {
            "series": series_name(event.season),
            "season": event.season,
            "round": event.round or None,
            "data_source": event.source,
            "date_start": event.date_start.date().isoformat(),
            "date_end": event.date_end.date().isoformat(),
            "days_until": days_until,
            "is_race_weekend": is_race_weekend,
            "country": country,
            "country_flag": _flag(country),
            "track_url": event.track_url,
            "track_length_km": _num("laenge"),
            "track_corners_right": _num("rechtskurven"),
            "track_corners_left": _num("linkskurven"),
            "track_longest_straight_m": _num("laengste_gerade"),
            "track_address": details.get("adresse"),
            "tickets_url": TICKETS_URL,
            "livestream_url": LIVESTREAM_URL,
            "livetiming_url": LIVETIMING_URL,
        }


# ---------------------------------------------------------------------------
# Season Calendar
# ---------------------------------------------------------------------------

class SeasonCalendarSensor(_EuroMotoSensor):
    _attr_icon = "mdi:calendar-month"
    _attr_name = "IDM Season Calendar"
    _attr_native_unit_of_measurement = "events"

    def __init__(self, coordinator: EuroMotoCoordinator) -> None:
        super().__init__(coordinator, "season_calendar")

    @property
    def native_value(self) -> int:
        today = today_local()
        return sum(1 for e in self.coordinator.data.calendar if e.date_end.date() >= today)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        today = today_local()
        total = len(data.calendar)
        completed = sum(1 for e in data.calendar if e.date_end.date() < today)

        return {
            "season": data.season,
            "series": series_name(data.season),
            "total_events": total,
            "completed_events": completed,
            "remaining_events": total - completed,
            "events": [
                {
                    "round": e.round or i + 1,
                    "name": e.name,
                    "date_start": e.date_start.date().isoformat(),
                    "date_end": e.date_end.date().isoformat(),
                    "country": e.country,
                    "country_flag": _flag(e.country),
                    "status": _event_status(e),
                    "data_source": e.source,
                }
                for i, e in enumerate(data.calendar)
            ],
        }


# ---------------------------------------------------------------------------
# Championship Standings (summary – leader as state)
# ---------------------------------------------------------------------------

class StandingsSensor(_EuroMotoSensor):
    _attr_icon = "mdi:trophy"

    _SUFFIX_MAP = {CLASS_SUPERBIKE: "sbk_standings", CLASS_SUPERSPORT: "ssp_standings", CLASS_SPORTBIKE: "spb_standings"}
    _NAME_MAP = {CLASS_SUPERBIKE: "IDM SBK Standings", CLASS_SUPERSPORT: "IDM SSP Standings", CLASS_SPORTBIKE: "IDM SPB Standings"}

    def __init__(self, coordinator: EuroMotoCoordinator, cls: str) -> None:
        super().__init__(coordinator, self._SUFFIX_MAP.get(cls, f"{cls.lower()}_standings"))
        self._cls = cls
        self._attr_name = self._NAME_MAP.get(cls, f"{cls} Standings")

    @property
    def _standings(self) -> list[dict[str, Any]]:
        return self.coordinator.data.standings.get(self._cls, [])

    @property
    def native_value(self) -> str | None:
        s = self._standings
        return s[0].get("name") if s else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        standings_season = data.standings_season.get(self._cls, data.season)
        return {
            "class": self._cls,
            "season": standings_season,
            # True in the off-season / before round 1: table is last year's final result
            "is_previous_season": standings_season != data.season,
            "last_updated": data.last_updated,
            "standings": self._standings,
        }


# ---------------------------------------------------------------------------
# All Riders + Bikes sensor
# ---------------------------------------------------------------------------

class AllRidersSensor(_EuroMotoSensor):
    _attr_icon = "mdi:account-group"

    _SUFFIX_MAP = {CLASS_SUPERBIKE: "sbk_riders", CLASS_SUPERSPORT: "ssp_riders", CLASS_SPORTBIKE: "spb_riders"}
    _NAME_MAP = {CLASS_SUPERBIKE: "IDM SBK Riders", CLASS_SUPERSPORT: "IDM SSP Riders", CLASS_SPORTBIKE: "IDM SPB Riders"}

    def __init__(self, coordinator: EuroMotoCoordinator, cls: str) -> None:
        super().__init__(coordinator, self._SUFFIX_MAP.get(cls, f"{cls.lower()}_riders"))
        self._cls = cls
        self._attr_name = self._NAME_MAP.get(cls, f"{cls} Riders")

    @property
    def _standings(self) -> list[dict[str, Any]]:
        return self.coordinator.data.standings.get(self._cls, [])

    def _roster(self) -> list[dict[str, Any]]:
        """Rider pages (photo/team/hometown) merged with standings (pos/points)."""
        standings = {r.get("number"): r for r in self._standings}
        entries = [
            e for e in self.coordinator.data.rider_entries
            if e.get("class") == self._cls and e.get("number") is not None
        ]
        riders: list[dict[str, Any]] = []
        seen: set = set()
        for e in entries:
            st = standings.get(e["number"], {})
            seen.add(e["number"])
            nation = st.get("nation") or e.get("nation")
            riders.append({
                "pos": st.get("pos"),
                "number": e["number"],
                "name": e.get("name") or st.get("name"),
                "nation": nation,
                "flag": _flag(nation) or st.get("flag", ""),
                "bike": e.get("bike") or st.get("bike"),
                "team": e.get("team") or st.get("team"),
                "points": st.get("points"),
                "age": e.get("age"),
                "hometown": e.get("hometown"),
                "photo": e.get("photo"),
            })
        for st in self._standings:  # guest/wildcard riders not on the rider pages
            if st.get("number") in seen:
                continue
            riders.append({
                "pos": st.get("pos"), "number": st.get("number"), "name": st.get("name"),
                "nation": st.get("nation"), "flag": st.get("flag") or _flag(st.get("nation")),
                "bike": st.get("bike"), "team": st.get("team"), "points": st.get("points"),
            })
        riders.sort(key=lambda r: (r["pos"] is None, r["pos"] or 0, str(r["number"])))
        return riders

    @property
    def native_value(self) -> int:
        return len(self._roster())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        riders = self._roster()
        bikes: dict[str, int] = {}
        for r in riders:
            brand = (r.get("bike") or "Unbekannt").split()[0]
            bikes[brand] = bikes.get(brand, 0) + 1
        return {
            "class": self._cls,
            "rider_count": len(riders),
            "riders": riders,
            "bikes_overview": dict(sorted(bikes.items())),
        }


# ---------------------------------------------------------------------------
# Driver Position Sensors  P1–P10
# ---------------------------------------------------------------------------

class DriverPositionSensor(_EuroMotoSensor):
    _attr_icon = "mdi:account-star"

    def __init__(self, coordinator: EuroMotoCoordinator, cls: str, pos: int) -> None:
        short = _CLASS_SHORT.get(cls, cls.lower())
        super().__init__(coordinator, f"{short}_p{pos}")
        self._cls = cls
        self._pos = pos
        self._attr_name = f"IDM {_CLASS_SHORT.get(cls, cls.lower()).upper()} P{pos}"

    def _entry(self) -> dict[str, Any] | None:
        for r in self.coordinator.data.standings.get(self._cls, []):
            if r.get("pos") == self._pos:
                return r
        return None

    @property
    def native_value(self) -> str:
        e = self._entry()
        return e.get("name") if e else "–"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        e = self._entry()
        if not e:
            return {"position": self._pos, "class": self._cls}
        nation = e.get("nation")
        return {
            "position": e.get("pos"),
            "number": e.get("number"),
            "nation": nation,
            "flag": _flag(nation),
            "bike": e.get("bike"),
            "points": e.get("points"),
            "class": self._cls,
        }


# ---------------------------------------------------------------------------
# Starting Grid Sensor
# ---------------------------------------------------------------------------

class StartingGridSensor(_EuroMotoSensor):
    _attr_icon = "mdi:flag-checkered"

    _SUFFIX_MAP = {CLASS_SUPERBIKE: "sbk_grid", CLASS_SUPERSPORT: "ssp_grid", CLASS_SPORTBIKE: "spb_grid"}
    _NAME_MAP = {CLASS_SUPERBIKE: "IDM SBK Grid", CLASS_SUPERSPORT: "IDM SSP Grid", CLASS_SPORTBIKE: "IDM SPB Grid"}

    def __init__(self, coordinator: EuroMotoCoordinator, cls: str) -> None:
        super().__init__(coordinator, self._SUFFIX_MAP.get(cls, f"{cls.lower()}_grid"))
        self._cls = cls
        self._attr_name = self._NAME_MAP.get(cls, f"{cls} Starting Grid")

    @property
    def _grid(self) -> list[dict[str, Any]]:
        return self.coordinator.data.grid.get(self._cls, [])

    @property
    def native_value(self) -> str:
        g = self._grid
        return g[0].get("name") if g else "–"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        info = self.coordinator.data.grid_info.get(self._cls, {})
        return {
            "class": self._cls,
            "season": info.get("season", self.coordinator.data.season),
            "event": info.get("event"),
            "round": info.get("round"),
            "race": info.get("race"),
            "pdf_url": info.get("pdf_url"),
            "grid": self._grid,
        }


# ---------------------------------------------------------------------------
# Favorite Rider (one sensor per configured rider number)
# ---------------------------------------------------------------------------

class FavoriteRiderSensor(_EuroMotoSensor):
    _attr_icon = "mdi:account-heart"

    def __init__(self, coordinator: EuroMotoCoordinator, rider_number: int, enabled_classes: list[str]) -> None:
        super().__init__(coordinator, f"favorite_rider_{rider_number}")
        self._rider_number = rider_number
        self._enabled_classes = enabled_classes
        self._attr_name = f"IDM Rider #{rider_number}"
        self.entity_id = f"sensor.euromoto_rider_{rider_number}"

    def _find(self) -> tuple[str, dict[str, Any]] | None:
        # 1. Standings PDF (has pos + points)
        for cls in self._enabled_classes:
            for entry in self.coordinator.data.standings.get(cls, []):
                if entry.get("number") == self._rider_number:
                    return cls, entry
        # 2. Starting grid PDF (has grid_pos, bike, nation – no championship points yet)
        for cls in self._enabled_classes:
            for entry in self.coordinator.data.grid.get(cls, []):
                if entry.get("number") == self._rider_number:
                    # Synthesise a standings-compatible dict with grid position
                    merged: dict[str, Any] = dict(entry)
                    merged.setdefault("pos", entry.get("grid_pos"))
                    merged["position_source"] = "grid"
                    return cls, merged
        # 3. Scraped rider entries (name/team/bike, no position)
        for entry in self.coordinator.data.rider_entries:
            if entry.get("number") == self._rider_number:
                return entry.get("class", ""), entry
        return None

    @property
    def native_value(self) -> str:
        found = self._find()
        return found[1].get("name") if found else "–"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        found = self._find()
        if not found:
            return {"number": self._rider_number}
        cls, e = found
        nation = e.get("nation")
        pos = e.get("pos") or e.get("grid_pos")
        attrs: dict[str, Any] = {
            "number": e.get("number"),
            "position": pos,
            "nation": nation,
            "flag": _flag(nation),
            "bike": e.get("bike"),
            "team": e.get("team", ""),
            "points": e.get("points"),
            "class": cls,
        }
        if e.get("position_source") == "grid":
            attrs["position_source"] = "Startaufstellung (Qualifikation)"
        data = self.coordinator.data
        entry = next(
            (r for r in data.rider_entries if r.get("number") == self._rider_number), {}
        )
        for k in ("photo", "age", "hometown"):
            if entry.get(k):
                attrs[k] = entry[k]
        if not attrs.get("team") and entry.get("team"):
            attrs["team"] = entry["team"]
        # Latest race results and grid slot of this rider
        races = {}
        for race, res in data.race_results.get(cls, {}).items():
            row = next((r for r in res.get("rows", []) if r.get("number") == self._rider_number), None)
            if row:
                races[race] = {
                    "event": res.get("event"),
                    "pos": row.get("pos"),
                    "status": row.get("status"),
                    "points": row.get("points"),
                    "best_time": row.get("best_time"),
                }
        if races:
            attrs["last_races"] = races
        slot = next((r for r in data.grid.get(cls, []) if r.get("number") == self._rider_number), None)
        if slot:
            attrs["grid_position"] = slot.get("grid_pos")
        live = data.live_timing
        if live and live.connected:
            row = next((r for r in live.rows if r.number == str(self._rider_number)), None)
            if row:
                attrs["live"] = {
                    "position": row.position, "gap": row.gap, "last_lap": row.last_lap,
                    "best_lap": row.best_lap, "laps": row.laps, "session": live.session.name,
                }
        return attrs


# ---------------------------------------------------------------------------
# Race results / Qualifying / Latest session (auto-discovered result PDFs)
# ---------------------------------------------------------------------------

def _rows_attr(rows: list[dict[str, Any]], limit: int | None = None) -> list[dict[str, Any]]:
    keep = ("pos", "status", "number", "name", "flag", "nation", "bike", "team",
            "laps", "gap", "diff", "best_time", "points", "q1", "q2")
    out = [{k: r[k] for k in keep if r.get(k) not in (None, "")} for r in rows]
    return out[:limit] if limit else out


class RaceResultSensor(_EuroMotoSensor):
    """Winner of the latest Race 1 / Race 2 of a class, full classification as attribute."""

    _attr_icon = "mdi:podium-gold"

    def __init__(self, coordinator: EuroMotoCoordinator, cls: str, race: str) -> None:
        short = _CLASS_SHORT.get(cls, cls.lower())
        super().__init__(coordinator, f"{short}_{race}")
        self._cls = cls
        self._race = race
        self._attr_name = f"IDM {short.upper()} {race.replace('race', 'Race ')}"

    @property
    def _res(self) -> dict[str, Any]:
        return self.coordinator.data.race_results.get(self._cls, {}).get(self._race, {})

    @property
    def native_value(self) -> str | None:
        rows = self._res.get("rows") or []
        return rows[0].get("name") if rows else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        res = self._res
        if not res:
            return {"class": self._cls, "race": self._race}
        rows = res.get("rows") or []
        return {
            "class": self._cls,
            "race": self._race,
            "event": res.get("event"),
            "round": res.get("round"),
            "season": res.get("season"),
            "date": res.get("date"),
            "start_time": res.get("time"),
            "laps": res.get("laps"),
            "winning_margin": res.get("winning_margin"),
            "avg_speed_kmh": res.get("avg_speed_kmh"),
            "fastest_lap": res.get("fastest_lap"),
            "podium": _rows_attr([r for r in rows if r.get("pos") in (1, 2, 3)]),
            "results": _rows_attr(rows),
            "announcements": res.get("announcements", []),
            "pdf_url": res.get("pdf_url"),
        }


class QualifyingSensor(_EuroMotoSensor):
    """Pole sitter of the latest qualifying/Superpole, full order as attribute."""

    _attr_icon = "mdi:timer-outline"

    def __init__(self, coordinator: EuroMotoCoordinator, cls: str) -> None:
        short = _CLASS_SHORT.get(cls, cls.lower())
        super().__init__(coordinator, f"{short}_qualifying")
        self._cls = cls
        self._attr_name = f"IDM {short.upper()} Qualifying"

    @property
    def _q(self) -> dict[str, Any]:
        return self.coordinator.data.qualifying.get(self._cls, {})

    @property
    def native_value(self) -> str | None:
        rows = self._q.get("rows") or []
        return rows[0].get("name") if rows else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        q = self._q
        if not q:
            return {"class": self._cls}
        rows = q.get("rows") or []
        return {
            "class": self._cls,
            "session": q.get("session_label"),
            "event": q.get("event"),
            "round": q.get("round"),
            "season": q.get("season"),
            "date": q.get("date"),
            "pole_time": rows[0].get("best_time") if rows else None,
            "results": _rows_attr(rows),
            "pdf_url": q.get("pdf_url"),
        }


class LatestSessionSensor(_EuroMotoSensor):
    """Most recently published session of the weekend (FP, Q, Superpole, Warm-up, Race)."""

    _attr_icon = "mdi:clipboard-list-outline"

    def __init__(self, coordinator: EuroMotoCoordinator, cls: str) -> None:
        short = _CLASS_SHORT.get(cls, cls.lower())
        super().__init__(coordinator, f"{short}_last_session")
        self._cls = cls
        self._attr_name = f"IDM {short.upper()} Last Session"

    @property
    def _s(self) -> dict[str, Any]:
        return self.coordinator.data.latest_session.get(self._cls, {})

    @property
    def native_value(self) -> str | None:
        return self._s.get("session_label")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        sess = self._s
        if not sess:
            return {"class": self._cls}
        rows = sess.get("rows") or []
        return {
            "class": self._cls,
            "event": sess.get("event"),
            "round": sess.get("round"),
            "date": sess.get("date"),
            "start_time": sess.get("time"),
            "leader": rows[0].get("name") if rows else None,
            "top10": _rows_attr(rows, 10),
            "pdf_url": sess.get("pdf_url"),
        }


# ---------------------------------------------------------------------------
# Race Weekend
# ---------------------------------------------------------------------------

class RaceWeekendSensor(_EuroMotoSensor):
    _attr_icon = "mdi:flag-checkered"
    _attr_name = "IDM Race Weekend"

    def __init__(self, coordinator: EuroMotoCoordinator) -> None:
        super().__init__(coordinator, "race_weekend")

    @property
    def native_value(self) -> str:
        today = today_local()
        for e in self.coordinator.data.calendar:
            if e.date_start.date() <= today <= e.date_end.date():
                return "active"
        return "inactive"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        today = today_local()
        active_event: TrackEvent | None = None
        for e in self.coordinator.data.calendar:
            if e.date_start.date() <= today <= e.date_end.date():
                active_event = e
                break
        if not active_event:
            return {}
        day_names = {0: "Monday", 1: "Tuesday", 2: "Wednesday", 3: "Thursday",
                     4: "Friday", 5: "Saturday", 6: "Sunday"}
        return {
            "event_name": active_event.name,
            "country_flag": _flag(active_event.country),
            "day": day_names.get(today.weekday(), ""),
            "livetiming_url": LIVETIMING_URL,
            "livestream_url": LIVESTREAM_URL,
        }


# ---------------------------------------------------------------------------
# Schedule helpers
# ---------------------------------------------------------------------------

_DAY_DE = {"friday": "Freitag", "saturday": "Samstag", "sunday": "Sonntag"}
_SESSION_ICON = {
    "FP1": "🔵", "FP2": "🔵", "FP3": "🔵",
    "Training": "🔵",
    "PreP": "🟡",
    "Q1": "🟡", "Q2": "🟡",
    "Qualifying": "🟡",
    "Superpole": "🟡", "Superpole 1": "🟡", "Superpole 2": "🟡",
    "Warm-up": "🟠",
    "Race 1": "🏁", "Race 2": "🏁",
}


def _event_start(calendar: list) -> date | None:
    """Return the start date of the next or current event."""
    today = today_local()
    for ev in calendar:
        if ev.date_end.date() >= today:
            return ev.date_start.date()
    return None


def _sessions_for_day(schedule: list[dict], day: str) -> list[dict]:
    return [s for s in schedule if s.get("day") == day]


def _next_session(schedule: list[dict], event_date_start: date) -> dict | None:
    """Return the first session that hasn't finished yet."""
    now = now_local()
    for day_key, weekday_offset in DAY_MAP.items():
        session_date = event_date_start + timedelta(
            days=(weekday_offset - event_date_start.weekday()) % 7
        )
        for s in _sessions_for_day(schedule, day_key):
            try:
                h, m = (
                    map(int, s["time_end"].split(":"))
                    if s.get("time_end")
                    else map(int, s["time_start"].split(":"))
                )
                session_end = datetime.combine(session_date, time(h, m))
                if session_end > now:
                    return {**s, "date": session_date.isoformat()}
            except (ValueError, AttributeError, KeyError):
                continue
    return None


def _upcoming_session(
    schedule: list[dict], event_date_start: date
) -> tuple[int | None, dict | None]:
    """Return (minutes_until_start, session) for the next session not yet started."""
    now = now_local()
    for day_key, weekday_offset in DAY_MAP.items():
        delta = (weekday_offset - event_date_start.weekday()) % 7
        session_date = event_date_start + timedelta(days=delta)
        for s in _sessions_for_day(schedule, day_key):
            try:
                h, m = map(int, s["time_start"].split(":"))
                session_start = datetime.combine(session_date, time(h, m))
                diff = (session_start - now).total_seconds() / 60
                if diff > 0:
                    return round(diff), s
            except (ValueError, AttributeError, KeyError):
                continue
    return None, None


# ---------------------------------------------------------------------------
# Session Countdown Sensor – minutes until the next session starts
# ---------------------------------------------------------------------------

class _MinuteTickMixin:
    """Re-evaluate state every minute – session state depends on the clock,
    not only on coordinator refreshes (which run every 30 min to 6 h)."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        from homeassistant.helpers.event import async_track_time_interval

        @callback
        def _push_update(_now):
            self.async_write_ha_state()

        self.async_on_remove(
            async_track_time_interval(self.hass, _push_update, timedelta(minutes=1))
        )


class SessionCountdownSensor(_MinuteTickMixin, _EuroMotoSensor):
    _attr_icon = "mdi:timer-sand"
    _attr_name = "IDM Session Countdown"
    _attr_native_unit_of_measurement = "min"

    def __init__(self, coordinator: EuroMotoCoordinator) -> None:
        super().__init__(coordinator, "session_countdown")

    def _values(self) -> tuple[int | None, dict | None]:
        start = _event_start(self.coordinator.data.calendar)
        if not start or not self.coordinator.data.schedule:
            return None, None
        return _upcoming_session(self.coordinator.data.schedule, start)

    @property
    def native_value(self) -> int | None:
        minutes, _ = self._values()
        return minutes

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        _, s = self._values()
        if not s:
            return {}
        return {
            "session": s.get("session"),
            "class": s.get("cls"),
            "day": _DAY_DE.get(s.get("day", ""), s.get("day", "")),
            "time_start": s.get("time_start"),
            "time_end": s.get("time_end"),
            "schedule_provisional": self.coordinator.data.schedule_source == "fallback",
        }


class WeekendScheduleSensor(_MinuteTickMixin, _EuroMotoSensor):
    _attr_icon = "mdi:calendar-clock"
    _attr_name = "IDM Weekend Schedule"

    def __init__(self, coordinator: EuroMotoCoordinator) -> None:
        super().__init__(coordinator, "weekend_schedule")

    @property
    def native_value(self) -> str | None:
        schedule = self.coordinator.data.schedule
        start = _event_start(self.coordinator.data.calendar)
        if not schedule or not start:
            return None
        nxt = _next_session(schedule, start)
        if not nxt:
            return "Kein weiteres Event"
        icon = _SESSION_ICON.get(nxt.get("session", ""), "📋")
        day_de = _DAY_DE.get(nxt.get("day", ""), nxt.get("day", ""))
        return f"{icon} {nxt.get('session')} {nxt.get('cls')} – {day_de} {nxt.get('time_start')}"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        schedule = self.coordinator.data.schedule
        start = _event_start(self.coordinator.data.calendar)
        if not schedule:
            return {}

        def _format(s: dict) -> dict:
            time_start = s.get("time_start", "")
            time_end = s.get("time_end", "")
            time_range = time_start
            if time_end and time_end > time_start:
                time_range += f"–{time_end}"
            return {
                "day": _DAY_DE.get(s.get("day", ""), s.get("day", "")),
                "time": time_range,
                "session": s.get("session"),
                "class": s.get("cls"),
                "icon": _SESSION_ICON.get(s.get("session", ""), "📋"),
                "is_race": s.get("race", False),
            }

        return {
            # "fallback" = timetable copied from an earlier event, NOT the
            # published one for this weekend – times are indicative only.
            "schedule_source": self.coordinator.data.schedule_source,
            # Official timetable images (euromoto.racing publishes them as JPGs)
            "timetable_images": self.coordinator.data.timetable_images,
            "schedule_provisional": self.coordinator.data.schedule_source == "fallback",
            "next_session": _next_session(schedule, start) if start else None,
            "friday": [_format(s) for s in _sessions_for_day(schedule, "friday")],
            "saturday": [_format(s) for s in _sessions_for_day(schedule, "saturday")],
            "sunday": [_format(s) for s in _sessions_for_day(schedule, "sunday")],
            "all_sessions": [_format(s) for s in schedule],
        }


# ---------------------------------------------------------------------------
# Live Timing Sensors
# ---------------------------------------------------------------------------

_FLAG_ICON = {
    "green": "🟢", "yellow": "🟡", "red": "🔴",
    "safety_car": "🚗", "vsc": "🐢", "chequered": "🏁", "finish": "🏁",
    "warmup": "🟠", "stop": "⏹️", "unknown": "⚫",
}


class LiveFlagSensor(_EuroMotoSensor):
    _attr_icon = "mdi:flag"
    _attr_name = "IDM Live Flag"

    def __init__(self, coordinator: EuroMotoCoordinator) -> None:
        super().__init__(coordinator, "live_flag")

    @property
    def native_value(self) -> str:
        lt = self.coordinator.data.live_timing
        if not lt or not lt.connected:
            return "offline"
        return lt.session.flag

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        lt = self.coordinator.data.live_timing
        if not lt:
            return {"connected": False}
        icon = _FLAG_ICON.get(lt.session.flag, "⚫")
        return {
            "connected": lt.connected,
            "flag_icon": icon,
            "session": lt.session.name,
        }


class LiveSessionSensor(_EuroMotoSensor):
    _attr_icon = "mdi:timer-play"
    _attr_name = "IDM Live Session"

    def __init__(self, coordinator: EuroMotoCoordinator) -> None:
        super().__init__(coordinator, "live_session")

    @property
    def native_value(self) -> str | None:
        lt = self.coordinator.data.live_timing
        if not lt or not lt.connected or not lt.session.name:
            return None
        s = lt.session
        return f"{s.group} – {s.name}" if s.group else s.name

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        lt = self.coordinator.data.live_timing
        if not lt or not lt.connected:
            return {"connected": False, "channel": lt.channel if lt else None,
                    "error": lt.error if lt else None}
        s = lt.session
        return {
            "connected": True,
            "channel": lt.channel,
            "event": s.event,
            "track": s.track,
            "class": s.group,
            "session": s.name,
            "flag": s.flag,
            "flag_icon": _FLAG_ICON.get(s.flag, "⚫"),
            "time_of_day": s.time_of_day,
            "race_time": s.race_time,
            "time_to_go": s.time_to_go,
            "laps": s.laps,
            "laps_to_go": s.laps_to_go,
            "best_lap": s.best_lap,
            "best_lap_by": s.best_lap_by,
            "riders_on_track": sum(1 for r in lt.rows if r.status == "racing"),
        }


class LiveLeaderboardSensor(_EuroMotoSensor):
    _attr_icon = "mdi:format-list-numbered"
    _attr_name = "IDM Live Leaderboard"

    def __init__(self, coordinator: EuroMotoCoordinator) -> None:
        super().__init__(coordinator, "live_leaderboard")

    @property
    def native_value(self) -> str | None:
        lt = self.coordinator.data.live_timing
        if not lt or not lt.connected or not lt.rows:
            return None
        leader = lt.rows[0]
        return f"P1: #{leader.number} {leader.name}" if leader.name else f"P1: #{leader.number}"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        lt = self.coordinator.data.live_timing
        if not lt:
            return {"connected": False}
        return {
            "connected": lt.connected,
            "session": lt.session.name,
            "class": lt.session.group,
            "flag": lt.session.flag,
            "flag_icon": _FLAG_ICON.get(lt.session.flag, "⚫"),
            "laps_to_go": lt.session.laps_to_go,
            "time_to_go": lt.session.time_to_go,
            "leaderboard": [
                {
                    "pos": r.position,
                    "number": r.number,
                    "name": r.name,
                    "class": r.cls,
                    "laps": r.laps,
                    "gap": r.gap,
                    "diff": r.diff,
                    "last_lap": r.last_lap,
                    "best_lap": r.best_lap,
                    "sectors": r.sectors,
                    "status": r.status,
                }
                for r in lt.rows[:30]
            ],
        }


class LiveIncidentsSensor(_EuroMotoSensor):
    _attr_icon = "mdi:alert-circle-outline"
    _attr_name = "IDM Live Incidents"

    def __init__(self, coordinator: EuroMotoCoordinator) -> None:
        super().__init__(coordinator, "live_incidents")

    @property
    def native_value(self) -> str | None:
        lt = self.coordinator.data.live_timing
        if not lt or not lt.incidents:
            return None
        latest = lt.incidents[0]
        if latest.rider:
            return f"{latest.kind.upper()}: #{latest.number} {latest.rider}"
        return f"{latest.kind.upper()}: {latest.text[:60]}"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        lt = self.coordinator.data.live_timing
        if not lt:
            return {}
        return {
            "connected": lt.connected,
            "incidents": [
                {
                    "time": inc.timestamp,
                    "number": inc.number,
                    "rider": inc.rider,
                    "kind": inc.kind,
                    "text": inc.text,
                }
                for inc in lt.incidents
            ],
        }
