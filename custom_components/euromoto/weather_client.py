"""Open-Meteo weather client for track conditions + race weekend forecast."""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

import aiohttp

from .const import OPEN_METEO_URL, WMO_TO_HA_CONDITION

_LOGGER = logging.getLogger(__name__)

_FORECAST_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude={lat}&longitude={lon}"
    "&hourly=temperature_2m,precipitation_probability,precipitation,weather_code,wind_speed_10m"
    "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,"
    "precipitation_probability_max,wind_speed_10m_max"
    "&wind_speed_unit=kmh&timezone=Europe%2FBerlin"
    "&start_date={start}&end_date={end}"
)
# Open-Meteo forecasts reach 16 days ahead
_MAX_FORECAST_DAYS = 15


def _condition(code: Any) -> str:
    try:
        return WMO_TO_HA_CONDITION.get(int(code), "exceptional")
    except (TypeError, ValueError):
        return "exceptional"


async def _get_json(session: aiohttp.ClientSession, url: str) -> dict[str, Any] | None:
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=20)) as resp:
        resp.raise_for_status()
        return await resp.json()


async def fetch_track_weather(
    session: aiohttp.ClientSession,
    lat: float,
    lon: float,
    track_name: str = "",
    weekend_start: date | None = None,
    weekend_end: date | None = None,
) -> dict[str, Any]:
    """Current weather at the track; plus hourly/daily forecast for the race
    weekend once it is within Open-Meteo's forecast range."""
    url = OPEN_METEO_URL.format(lat=lat, lon=lon)
    try:
        data = await _get_json(session, url) or {}
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("Failed to fetch weather for %s (%s, %s): %s", track_name, lat, lon, exc)
        return {}

    try:
        cur = data.get("current", {})
        wmo_code = int(cur.get("weather_code", -1))
        result: dict[str, Any] = {
            "condition": _condition(wmo_code),
            "wmo_code": wmo_code,
            "temperature": cur.get("temperature_2m"),
            "humidity": cur.get("relative_humidity_2m"),
            "precipitation": cur.get("precipitation"),
            "wind_speed": cur.get("wind_speed_10m"),
            "wind_bearing": cur.get("wind_direction_10m"),
            "pressure": cur.get("surface_pressure"),
            "track_name": track_name,
            "latitude": lat,
            "longitude": lon,
        }
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("Error parsing weather response for %s: %s", track_name, exc)
        return {}

    if weekend_start and weekend_end:
        today = date.today()
        start = max(weekend_start, today)
        end = min(weekend_end, today + timedelta(days=_MAX_FORECAST_DAYS))
        if start <= end:
            try:
                fc = await _get_json(
                    session,
                    _FORECAST_URL.format(lat=lat, lon=lon, start=start.isoformat(), end=end.isoformat()),
                ) or {}
                result.update(_parse_forecast(fc))
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("Forecast fetch failed for %s: %s", track_name, exc)
    return result


def _parse_forecast(fc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    hourly = fc.get("hourly") or {}
    times = hourly.get("time") or []
    out["forecast_hourly"] = [
        {
            "datetime": t,
            "condition": _condition((hourly.get("weather_code") or [None] * len(times))[i]),
            "temperature": (hourly.get("temperature_2m") or [None] * len(times))[i],
            "precipitation": (hourly.get("precipitation") or [None] * len(times))[i],
            "precipitation_probability": (hourly.get("precipitation_probability") or [None] * len(times))[i],
            "wind_speed": (hourly.get("wind_speed_10m") or [None] * len(times))[i],
        }
        for i, t in enumerate(times)
    ]
    daily = fc.get("daily") or {}
    days = daily.get("time") or []
    out["forecast_daily"] = [
        {
            "datetime": d,
            "condition": _condition((daily.get("weather_code") or [None] * len(days))[i]),
            "temperature": (daily.get("temperature_2m_max") or [None] * len(days))[i],
            "templow": (daily.get("temperature_2m_min") or [None] * len(days))[i],
            "precipitation": (daily.get("precipitation_sum") or [None] * len(days))[i],
            "precipitation_probability": (daily.get("precipitation_probability_max") or [None] * len(days))[i],
            "wind_speed": (daily.get("wind_speed_10m_max") or [None] * len(days))[i],
        }
        for i, d in enumerate(days)
    ]
    return out
