"""Calendar platform for Euro Moto race weekends."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_CALENDAR_ONLY_SELECTED,
    CONF_CLASSES,
    DOMAIN,
    LIVETIMING_URL,
    LIVESTREAM_URL,
    TICKETS_URL,
)
from .coordinator import EuroMotoCoordinator
from .scraper import TrackEvent
from .util import TRACK_TZ, series_name, today_local

_DEVICE_INFO = DeviceInfo(identifiers={(DOMAIN, "euromoto")}, name="IDM")

_DAY_WEEKDAY = {"friday": 4, "saturday": 5, "sunday": 6}

_SESSION_ICON = {
    "FP1": "🔵", "FP2": "🔵", "FP3": "🔵",
    "PreP": "🟡",
    "Q1": "🟡", "Q2": "🟡",
    "Superpole": "🟡", "Superpole 1": "🟡", "Superpole 2": "🟡",
    "Warm-up": "🟠",
    "Race 1": "🏁", "Race 2": "🏁",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: EuroMotoCoordinator = hass.data[DOMAIN][entry.entry_id]
    only_classes: list[str] | None = None
    if entry.options.get(CONF_CALENDAR_ONLY_SELECTED):
        only_classes = entry.options.get(CONF_CLASSES, entry.data.get(CONF_CLASSES, []))
    async_add_entities([EuroMotoCalendar(coordinator, only_classes)])


def _to_calendar_event(event: TrackEvent, round_num: int) -> CalendarEvent:
    """Compact all-day event covering the full race weekend."""
    start = event.date_start.date()
    end = event.date_end.date() + timedelta(days=1)  # HA: exclusive end for all-day
    country = f" ({event.country})" if event.country else ""
    description = (
        f"{series_name(event.season)} {event.season} · Runde {round_num}\n"
        f"🎟️ {TICKETS_URL}\n"
        f"📺 {LIVESTREAM_URL}\n"
        f"⏱️ {LIVETIMING_URL}"
    )
    return CalendarEvent(
        start=start,
        end=end,
        summary=f"{series_name(event.season)} {event.name}{country}",
        description=description,
        location=event.details.get("adresse") if event.details else None,
    )


def _session_date(event: TrackEvent, day_key: str) -> date | None:
    target_wd = _DAY_WEEKDAY.get(day_key)
    if target_wd is None:
        return None
    delta = (target_wd - event.date_start.weekday()) % 7
    d = event.date_start.date() + timedelta(days=delta)
    return d if d <= event.date_end.date() else None


def _session_to_calendar_event(
    event: TrackEvent,
    session: dict,
    round_num: int,
    provisional: bool = False,
) -> CalendarEvent | None:
    """Timed CalendarEvent for a single session."""
    day_key = session.get("day", "")
    time_start = session.get("time_start", "")
    time_end = session.get("time_end", "")
    if not day_key or not time_start:
        return None

    d = _session_date(event, day_key)
    if d is None:
        return None

    try:
        tz = TRACK_TZ
        h_s, m_s = map(int, time_start.split(":"))
        start_dt = datetime(d.year, d.month, d.day, h_s, m_s, tzinfo=tz)
        if time_end and time_end > time_start:
            h_e, m_e = map(int, time_end.split(":"))
            end_dt = datetime(d.year, d.month, d.day, h_e, m_e, tzinfo=tz)
        else:
            end_dt = start_dt + timedelta(minutes=30)
    except ValueError:
        return None

    session_name = session.get("session", "")
    cls = session.get("cls", "")
    is_streamed = session.get("streamed", False)

    icon = _SESSION_ICON.get(session_name, "📋")
    stream_tag = " 📺" if is_streamed else ""
    # Short summary: icon + session name + class + stream indicator
    summary = f"{icon} {session_name} – {cls}{stream_tag}"

    # Minimal description: just what matters
    if is_streamed:
        description = f"📺 {LIVESTREAM_URL}"
    else:
        description = f"⏱️ {LIVETIMING_URL}"
    if provisional:
        description = (
            "⚠️ Vorläufig – Zeitplan vom Vorjahr/anderer Strecke, "
            "offizieller Zeitplan noch nicht veröffentlicht.\n" + description
        )

    return CalendarEvent(
        start=start_dt,
        end=end_dt,
        summary=summary,
        description=description,
    )


class EuroMotoCalendar(CoordinatorEntity[EuroMotoCoordinator], CalendarEntity):
    _attr_name = "IDM Race Calendar"
    _attr_icon = "mdi:calendar-star"
    _attr_device_info = _DEVICE_INFO

    def __init__(
        self, coordinator: EuroMotoCoordinator, only_classes: list[str] | None = None
    ) -> None:
        super().__init__(coordinator)
        self._only_classes = set(only_classes) if only_classes else None
        self._attr_unique_id = "euromoto_race_calendar"
        self.entity_id = "calendar.euromoto_race_calendar"

    @property
    def event(self) -> CalendarEvent | None:
        """Return current or next upcoming race weekend event."""
        if not self.coordinator.data:
            return None
        today = today_local()
        for ev in self.coordinator.data.all_events:
            if ev.date_end.date() >= today:
                return _to_calendar_event(ev, ev.round or 1)
        return None

    async def async_get_events(
        self,
        hass: HomeAssistant,
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        result: list[CalendarEvent] = []
        data = self.coordinator.data
        if not data:
            return result
        today = today_local()

        # Round numbers are per season
        rounds: dict[int, int] = {}
        per_season: dict[int, int] = {}
        for ev in sorted(data.all_events, key=lambda e: e.date_start):
            per_season[ev.season] = per_season.get(ev.season, 0) + 1
            rounds[id(ev)] = ev.round or per_season[ev.season]

        current = next((e for e in data.all_events if e.date_end.date() >= today), None)

        for ev in data.all_events:
            round_num = rounds[id(ev)]
            # All-day overview for the weekend (exclusive end)
            weekend_start = datetime.combine(ev.date_start.date(), time.min, start_date.tzinfo)
            weekend_end = datetime.combine(
                ev.date_end.date() + timedelta(days=1), time.min, start_date.tzinfo
            )
            if weekend_end > start_date and weekend_start < end_date:
                result.append(_to_calendar_event(ev, round_num))

            # Individual sessions only for the current/next weekend - the only
            # one we actually have (or try to get) a timetable for. Showing a
            # copied timetable on every future weekend would be made-up data.
            if ev is not current:
                continue
            provisional = data.schedule_source == "fallback"
            for session in data.schedule:
                if self._only_classes and session.get("cls") not in self._only_classes:
                    continue
                cal_ev = _session_to_calendar_event(ev, session, round_num, provisional)
                if cal_ev is None:
                    continue
                if cal_ev.end > start_date and cal_ev.start < end_date:
                    result.append(cal_ev)

        return result
