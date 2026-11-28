"""Diagnostics download: what each data source delivered (no personal data)."""
from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    data = coordinator.data
    if data is None:
        return {"options": dict(entry.options), "data": None}
    lt = data.live_timing
    idx = coordinator.results_client.index
    return {
        "options": dict(entry.options),
        "last_update_success": coordinator.last_update_success,
        "last_updated": data.last_updated,
        "season": data.season,
        "sources": data.sources,
        "calendar": [
            {
                "round": e.round, "name": e.name, "start": e.date_start.date().isoformat(),
                "end": e.date_end.date().isoformat(), "slug": e.slug, "source": e.source,
            }
            for e in data.calendar
        ],
        "results_index": {
            "error": coordinator.results_client.last_error,
            "consecutive_failures": coordinator.results_client.consecutive_failures,
            "standings_files": idx.standings if idx else {},
            "events": {
                season: [
                    {"round": e.round, "track": e.track, "classes": {c: sorted(s) for c, s in e.sessions.items()}}
                    for e in evs
                ]
                for season, evs in (idx.events.items() if idx else [])
            },
        },
        "standings": {
            cls: {"season": data.standings_season.get(cls), "rows": len(rows),
                  "leader": rows[0] if rows else None}
            for cls, rows in data.standings.items()
        },
        "race_results": {
            cls: {race: {"event": r.get("event"), "rows": len(r.get("rows", [])), "pdf": r.get("pdf_url")}
                  for race, r in races.items()}
            for cls, races in data.race_results.items()
        },
        "qualifying": {cls: {"session": q.get("session_label"), "rows": len(q.get("rows", []))}
                       for cls, q in data.qualifying.items()},
        "grid": {cls: len(rows) for cls, rows in data.grid.items()},
        "rider_entries": len(data.rider_entries),
        "schedule": {"source": data.schedule_source, "sessions": len(data.schedule),
                     "timetable_images": data.timetable_images},
        "weather": {k: v for k, v in data.track_weather.items() if not k.startswith("forecast")},
        "live_timing": {
            "connected": lt.connected, "channel": lt.channel, "error": lt.error,
            "flag": lt.session.flag, "session": lt.session.name, "rows": len(lt.rows),
            "channels": lt.channels,
        } if lt else None,
    }
