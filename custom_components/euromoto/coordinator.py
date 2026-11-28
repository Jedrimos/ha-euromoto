"""DataUpdateCoordinator for the IDM (2026: Euro Moto) integration."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    DAY_MAP,
    DOMAIN,
    SCHEDULE_FALLBACK,
    SCHEDULES_BY_SLUG,
    TRACK_COORDINATES,
    TRACK_DATA_FALLBACK,
    UPDATE_INTERVAL_NORMAL_HOURS,
    UPDATE_INTERVAL_RACE_MINUTES,
)
from .livetiming import EuroMotoLiveTiming, LiveTimingState
from .pdf_parser import EuroMotoPdfParser
from .scraper import EuroMotoScraper, TrackEvent, _parse_schedule
from .util import today_local
from .weather_client import fetch_track_weather

_LOGGER = logging.getLogger(__name__)

@dataclass
class EuroMotoData:
    # Events of the active season only (next upcoming season, or the last one
    # if nothing is scheduled yet). Sensors use this.
    calendar: list[TrackEvent] = field(default_factory=list)
    # Every known event across seasons (calendar entity).
    all_events: list[TrackEvent] = field(default_factory=list)
    standings: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # Season the standings of each class belong to – in the off-season / before
    # the first race this is the previous season's final table.
    standings_season: dict[str, int] = field(default_factory=dict)
    grid: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    track_weather: dict[str, Any] = field(default_factory=dict)
    schedule: list[dict[str, Any]] = field(default_factory=list)
    # "mylaps" | "pdf" | "website" = published for this weekend;
    # "fallback" = hardcoded template from an earlier event (provisional)
    schedule_source: str = "fallback"
    season: int = 0
    rider_entries: list[dict[str, Any]] = field(default_factory=list)
    live_timing: LiveTimingState | None = None
    last_updated: str | None = None


def _is_race_weekend(calendar: list[TrackEvent]) -> bool:
    today = today_local()
    return any(e.date_start.date() <= today <= e.date_end.date() for e in calendar)


def _next_event(calendar: list[TrackEvent]) -> TrackEvent | None:
    today = today_local()
    upcoming = [e for e in calendar if e.date_end.date() >= today]
    return upcoming[0] if upcoming else None


def _track_slug(event: TrackEvent) -> str | None:
    return event.slug


def _active_season(events: list[TrackEvent]) -> int:
    """Season of the next/current event, else the most recent season."""
    nxt = _next_event(events)
    if nxt:
        return nxt.season
    if events:
        return max(e.season for e in events)
    return today_local().year


def _season_events(events: list[TrackEvent], season: int) -> list[TrackEvent]:
    """Events of one season with their round numbers filled in."""
    season_events = sorted((e for e in events if e.season == season), key=lambda e: e.date_start)
    for i, ev in enumerate(season_events):
        ev.round = i + 1
    return season_events


def _started_rounds(season_events: list[TrackEvent]) -> list[int]:
    """Rounds that have started, most recent first (for grid PDF lookup)."""
    today = today_local()
    return [e.round for e in reversed(season_events) if e.date_start.date() <= today]


def _is_valid_schedule(schedule: list[dict]) -> bool:
    """Return True only if the schedule looks like real multi-day race data."""
    if len(schedule) < 3:
        return False
    days = {s.get("day") for s in schedule if s.get("day")}
    if len(days) < 2:
        return False
    bad = sum(
        1 for s in schedule
        if s.get("time_start") and s.get("time_end")
        and s["time_end"] < s["time_start"]
    )
    if bad > len(schedule) // 2:
        return False
    return True


def _best_fallback_key(slug: str, lookup: dict) -> str | None:
    """Find the best matching key in a dict for a URL slug via partial match."""
    if not slug:
        return None
    if slug in lookup:
        return slug
    for key in lookup:
        if key in slug:
            return key
    for key in lookup:
        if slug in key:
            return key
    return None


def _merge_fallback(details: dict[str, Any], slug: str) -> dict[str, Any]:
    """Fill missing keys from hardcoded fallback data."""
    key = _best_fallback_key(slug, TRACK_DATA_FALLBACK)
    fallback = TRACK_DATA_FALLBACK.get(key, {}) if key else {}
    return {**fallback, **details}  # scraped data wins over fallback


async def _safe(coro, default, what: str):
    """Await coro; log and return default instead of failing the whole refresh."""
    try:
        return await coro
    except Exception as exc:  # noqa: BLE001 - one bad source must not kill the rest
        _LOGGER.debug("%s failed: %s", what, exc)
        return default


class EuroMotoCoordinator(DataUpdateCoordinator[EuroMotoData]):
    def __init__(
        self,
        hass: HomeAssistant,
        enabled_classes: list[str],
        favorite_riders: list[int] | None = None,
        live_tenant_id: str = "c1",
    ) -> None:
        self._enabled_classes = enabled_classes
        self._favorite_riders = favorite_riders or []
        self._live_tenant_id = live_tenant_id
        self._track_details_cache: dict[str, dict[str, Any]] = {}
        self._rider_entries_cache: list[dict[str, Any]] | None = None
        self._live_timing: EuroMotoLiveTiming | None = None
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(hours=UPDATE_INTERVAL_NORMAL_HOURS),
        )

    def _get_session(self) -> aiohttp.ClientSession:
        # HA's shared session: managed (and closed) by HA, honours its SSL/proxy
        # config. Browser-like headers are added per request by scraper/pdf_parser.
        return async_get_clientsession(self.hass)

    async def _async_update_data(self) -> EuroMotoData:
        session = self._get_session()
        scraper = EuroMotoScraper(session)
        pdf_parser = EuroMotoPdfParser(session)
        prev = self.data

        # ── 1. Calendar first: season + round numbers drive everything else ──
        all_events = await _safe(scraper.fetch_calendar(), [], "Calendar fetch")
        if not all_events and prev:
            all_events = prev.all_events
        season = _active_season(all_events)
        calendar = _season_events(all_events, season)
        started = _started_rounds(calendar)

        # ── 2. Standings + grid in parallel ─────────────────────────────────
        async def _standings(cls: str) -> tuple[list[dict[str, Any]], int]:
            rows = await pdf_parser.fetch_standings(cls, season)
            if rows:
                return rows, season
            # Off-season / before round 1: show last season's final table
            rows = await pdf_parser.fetch_standings(cls, season - 1)
            return rows, season - 1

        async def _grid(cls: str) -> list[dict[str, Any]]:
            if not started:
                return []
            return await pdf_parser.fetch_starting_grid(cls, season, started[:2])

        classes = list(self._enabled_classes)
        standings_res, grid_res = await asyncio.gather(
            asyncio.gather(*(_safe(_standings(c), ([], season), f"Standings {c}") for c in classes)),
            asyncio.gather(*(_safe(_grid(c), [], f"Grid {c}") for c in classes)),
        )

        standings: dict[str, list[dict[str, Any]]] = {}
        standings_season: dict[str, int] = {}
        grid: dict[str, list[dict[str, Any]]] = {}
        for cls, (rows, rows_season), grid_rows in zip(classes, standings_res, grid_res):
            # A transient fetch failure must not wipe data we already had.
            if not rows and prev and prev.standings.get(cls):
                rows = prev.standings[cls]
                rows_season = prev.standings_season.get(cls, rows_season)
            standings[cls] = rows
            standings_season[cls] = rows_season
            if not grid_rows and prev and prev.season == season and prev.grid.get(cls):
                grid_rows = prev.grid[cls]
            grid[cls] = grid_rows

        # ── 3. Track details (cached once successfully scraped) ─────────────
        for event in all_events:
            slug = _track_slug(event)
            if not slug:
                continue
            cached = self._track_details_cache.get(slug)
            if cached is not None:
                event.details = cached
                continue
            # Only scrape tracks of the active season; others get fallback data.
            scraped: dict[str, Any] = {}
            if event.season == season:
                scraped = await _safe(scraper.fetch_track_details(slug), {}, f"Track details {slug}")
            event.details = _merge_fallback(scraped, slug)
            if scraped:
                self._track_details_cache[slug] = event.details

        # ── 4. Rider entries (cached once a fetch actually succeeds) ────────
        if not self._rider_entries_cache:
            self._rider_entries_cache = await _safe(
                scraper.fetch_rider_entries(), [], "Rider entries fetch"
            )
        rider_entries = self._rider_entries_cache

        # ── 5. Weather for the next event's track ───────────────────────────
        track_weather: dict[str, Any] = {}
        next_ev = _next_event(calendar)
        if next_ev:
            coord_key = _best_fallback_key(_track_slug(next_ev) or "", TRACK_COORDINATES)
            coords = TRACK_COORDINATES.get(coord_key) if coord_key else None
            if coords:
                track_weather = await _safe(
                    fetch_track_weather(session, coords[0], coords[1], next_ev.name),
                    {}, f"Weather {next_ev.name}",
                )

        # ── 6. Refresh cadence + live timing ────────────────────────────────
        is_race_wknd = _is_race_weekend(calendar)
        self.update_interval = timedelta(
            minutes=UPDATE_INTERVAL_RACE_MINUTES
            if is_race_wknd
            else UPDATE_INTERVAL_NORMAL_HOURS * 60
        )
        if is_race_wknd:
            if self._live_timing is None:
                self._live_timing = EuroMotoLiveTiming(session, self._live_tenant_id)
                self._live_timing.add_update_callback(self._on_live_update)
            await _safe(self._live_timing.async_start(), None, "Live timing start")
        elif self._live_timing is not None:
            await _safe(self._live_timing.async_stop(), None, "Live timing stop")

        # ── 7. Timetable for the current/next weekend ───────────────────────
        schedule, schedule_source = await self._fetch_schedule(
            scraper, pdf_parser, next_ev, season
        )

        return EuroMotoData(
            calendar=calendar,
            all_events=all_events,
            standings=standings,
            standings_season=standings_season,
            grid=grid,
            track_weather=track_weather,
            schedule=schedule,
            schedule_source=schedule_source,
            season=season,
            rider_entries=rider_entries,
            live_timing=self._live_timing.state if self._live_timing else None,
            last_updated=datetime.now(timezone.utc).isoformat(),
        )

    async def _fetch_schedule(
        self,
        scraper: EuroMotoScraper,
        pdf_parser: EuroMotoPdfParser,
        event: TrackEvent | None,
        season: int,
    ) -> tuple[list[dict[str, Any]], str]:
        schedule: list[dict[str, Any]] = []
        source = "fallback"
        slug = (_track_slug(event) or "") if event else ""

        # Published timetables only exist shortly before the weekend – don't
        # hammer three sources every 6 h during the winter break.
        if event and (event.date_start.date() - today_local()).days <= 21:
            # 1. MyLaps results server (structured data, most reliable)
            mylaps = await _safe(scraper.fetch_schedule_mylaps(slug), [], "MyLaps schedule")
            if _is_valid_schedule(mylaps):
                schedule, source = mylaps, "mylaps"
            # 2. Timetable PDF from results.bike-promotion.com
            if not schedule:
                pdf_lines = await _safe(
                    pdf_parser.fetch_schedule(event.round or 1, season), [], "PDF schedule"
                )
                if pdf_lines:
                    parsed = _parse_schedule("\n".join(f"<p>{ln}</p>" for ln in pdf_lines))
                    if _is_valid_schedule(parsed):
                        schedule, source = parsed, "pdf"
            # 3. Website (incl. PDF links on track pages)
            if not schedule:
                html_schedule = await _safe(scraper.fetch_schedule(event), [], "Website schedule")
                if _is_valid_schedule(html_schedule):
                    schedule, source = html_schedule, "website"

        if not schedule:
            key = _best_fallback_key(slug, SCHEDULES_BY_SLUG)
            schedule = list(SCHEDULES_BY_SLUG.get(key, SCHEDULE_FALLBACK) if key else SCHEDULE_FALLBACK)
            source = "fallback"

        # Consumers return the first match in list order – enforce time order.
        schedule = sorted(
            schedule,
            key=lambda s: (DAY_MAP.get(s.get("day", ""), 99), s.get("time_start", "")),
        )
        return schedule, source

    def _on_live_update(self, state: LiveTimingState) -> None:
        """Called by EuroMotoLiveTiming whenever new data arrives – push to HA."""
        if self.data is None:
            return
        self.data.live_timing = state
        self.async_set_updated_data(self.data)

    async def async_shutdown(self) -> None:
        if self._live_timing:
            await self._live_timing.async_stop()
        await super().async_shutdown()
