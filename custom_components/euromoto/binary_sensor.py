"""Binary sensor platform for IDM (2026: Euro Moto)."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DAY_MAP,
    DOMAIN,
    LIVETIMING_URL,
    LIVESTREAM_URL,
    NATION_FLAGS,
    WEEKDAY_DAY,
)
from .coordinator import EuroMotoCoordinator
from .scraper import TrackEvent
from .util import now_local, today_local

_DEVICE_INFO = DeviceInfo(identifiers={(DOMAIN, "euromoto")}, name="IDM")


def _active_event(calendar: list[TrackEvent]) -> TrackEvent | None:
    today = today_local()
    for ev in calendar:
        if ev.date_start.date() <= today <= ev.date_end.date():
            return ev
    return None


def _session_state(
    schedule: list[dict], event_start: date
) -> tuple[bool, bool, dict | None]:
    """Return (any_session_active, race_active, session_dict) for the current moment."""
    now = now_local()
    day_key = WEEKDAY_DAY.get(now.weekday())
    if not day_key:
        return False, False, None

    delta = (DAY_MAP[day_key] - event_start.weekday()) % 7
    session_date = event_start + timedelta(days=delta)

    for s in schedule:
        if s.get("day") != day_key:
            continue
        try:
            sh, sm = map(int, s["time_start"].split(":"))
            start_dt = datetime.combine(session_date, time(sh, sm))
            if s.get("time_end"):
                eh, em = map(int, s["time_end"].split(":"))
                end_dt = datetime.combine(session_date, time(eh, em))
            else:
                end_dt = start_dt + timedelta(minutes=30)
            if start_dt <= now <= end_dt:
                return True, s.get("race", False), s
        except (ValueError, AttributeError, KeyError):
            continue
    return False, False, None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: EuroMotoCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        RaceWeekendBinarySensor(coordinator),
        SessionActiveBinarySensor(coordinator),
        RaceActiveBinarySensor(coordinator),
    ])


class _EuroMotoBinarySensor(
    CoordinatorEntity[EuroMotoCoordinator], BinarySensorEntity
):
    _attr_should_poll = False
    _attr_device_info = _DEVICE_INFO

    def __init__(self, coordinator: EuroMotoCoordinator, unique_suffix: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"euromoto_{unique_suffix}"

    async def async_added_to_hass(self) -> None:
        """Re-evaluate every minute.

        Session/race state depends on the clock. Previously it was only
        recomputed on coordinator refreshes (every 30 min on race weekends),
        so sessions switched on/off up to half an hour late - or were missed
        entirely when shorter than the refresh interval.
        """
        await super().async_added_to_hass()
        from homeassistant.helpers.event import async_track_time_interval

        @callback
        def _tick(_now) -> None:
            self.async_write_ha_state()

        self.async_on_remove(
            async_track_time_interval(self.hass, _tick, timedelta(minutes=1))
        )

    @property
    def _cached_ev(self) -> TrackEvent | None:
        data = self.coordinator.data
        return _active_event(data.calendar) if data else None

    @property
    def _cached_session(self) -> tuple[bool, bool, dict | None]:
        ev = self._cached_ev
        if not ev:
            return False, False, None
        return _session_state(self.coordinator.data.schedule, ev.date_start.date())


class RaceWeekendBinarySensor(_EuroMotoBinarySensor):
    _attr_name = "IDM Race Weekend"
    _attr_icon = "mdi:racing-helmet"
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(self, coordinator: EuroMotoCoordinator) -> None:
        super().__init__(coordinator, "bs_race_weekend")
        self.entity_id = "binary_sensor.euromoto_race_weekend"

    @property
    def is_on(self) -> bool:
        return self._cached_ev is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        ev = self._cached_ev
        if not ev:
            return {}
        return {
            "event_name": ev.name,
            "country": ev.country,
            "flag": NATION_FLAGS.get(ev.country or "", ""),
            "livetiming_url": LIVETIMING_URL,
            "livestream_url": LIVESTREAM_URL,
        }


class SessionActiveBinarySensor(_EuroMotoBinarySensor):
    _attr_name = "IDM Session Active"
    _attr_icon = "mdi:timer-play"
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(self, coordinator: EuroMotoCoordinator) -> None:
        super().__init__(coordinator, "bs_session_active")
        self.entity_id = "binary_sensor.euromoto_session_active"

    @property
    def is_on(self) -> bool:
        active, _, _ = self._cached_session
        return active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        _, _, s = self._cached_session
        if not s:
            return {}
        return {
            "session": s.get("session"),
            "class": s.get("cls"),
            "time_start": s.get("time_start"),
            "time_end": s.get("time_end"),
            "is_race": s.get("race", False),
        }


class RaceActiveBinarySensor(_EuroMotoBinarySensor):
    _attr_name = "IDM Race Active"
    _attr_icon = "mdi:flag-checkered"
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(self, coordinator: EuroMotoCoordinator) -> None:
        super().__init__(coordinator, "bs_race_active")
        self.entity_id = "binary_sensor.euromoto_race_active"

    @property
    def is_on(self) -> bool:
        _, race_active, _ = self._cached_session
        return race_active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        _, is_race, s = self._cached_session
        if not s or not is_race:
            return {}
        return {
            "session": s.get("session"),
            "class": s.get("cls"),
            "time_start": s.get("time_start"),
            "time_end": s.get("time_end"),
        }
