"""Weather platform – current conditions at the next race track."""
from __future__ import annotations

from homeassistant.components.weather import Forecast, WeatherEntity, WeatherEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfPressure, UnitOfSpeed, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import EuroMotoCoordinator

_DEVICE_INFO = DeviceInfo(identifiers={(DOMAIN, "euromoto")}, name="IDM")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: EuroMotoCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([TrackWeatherEntity(coordinator)])


class TrackWeatherEntity(CoordinatorEntity[EuroMotoCoordinator], WeatherEntity):
    _attr_name = "IDM Track Weather"
    _attr_unique_id = "euromoto_track_weather"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_native_wind_speed_unit = UnitOfSpeed.KILOMETERS_PER_HOUR
    _attr_native_pressure_unit = UnitOfPressure.HPA
    _attr_device_info = _DEVICE_INFO
    _attr_supported_features = (
        WeatherEntityFeature.FORECAST_HOURLY | WeatherEntityFeature.FORECAST_DAILY
    )

    def __init__(self, coordinator: EuroMotoCoordinator) -> None:
        super().__init__(coordinator)
        self.entity_id = "weather.euromoto_track_weather"

    def _handle_coordinator_update(self) -> None:
        super()._handle_coordinator_update()
        # Push new forecasts to subscribed cards
        self.hass.async_create_task(self.async_update_listeners(None))

    async def async_forecast_hourly(self) -> list[Forecast] | None:
        """Hourly forecast for the race weekend (once within 16 days)."""
        return self._wx.get("forecast_hourly") or None

    async def async_forecast_daily(self) -> list[Forecast] | None:
        """Daily forecast for the race weekend days."""
        return self._wx.get("forecast_daily") or None

    @property
    def _wx(self) -> dict:
        return self.coordinator.data.track_weather

    @property
    def available(self) -> bool:
        return bool(self._wx)

    @property
    def condition(self) -> str | None:
        return self._wx.get("condition")

    @property
    def native_temperature(self) -> float | None:
        return self._wx.get("temperature")

    @property
    def humidity(self) -> float | None:
        return self._wx.get("humidity")

    @property
    def native_wind_speed(self) -> float | None:
        return self._wx.get("wind_speed")

    @property
    def wind_bearing(self) -> float | None:
        return self._wx.get("wind_bearing")

    @property
    def native_pressure(self) -> float | None:
        return self._wx.get("pressure")

    @property
    def native_precipitation(self) -> float | None:
        return self._wx.get("precipitation")

    @property
    def extra_state_attributes(self) -> dict:
        wx = self._wx
        if not wx:
            return {}
        return {
            "track_name": wx.get("track_name"),
            "latitude": wx.get("latitude"),
            "longitude": wx.get("longitude"),
            "wmo_code": wx.get("wmo_code"),
            # Rain chance per race day – handy for dashboards/automations
            "race_weekend_forecast": [
                {
                    "date": d.get("datetime"),
                    "condition": d.get("condition"),
                    "temp_max": d.get("temperature"),
                    "temp_min": d.get("templow"),
                    "rain_probability": d.get("precipitation_probability"),
                }
                for d in wx.get("forecast_daily") or []
            ],
        }
