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
from .events import fire_data_events, fire_live_events
from .issues import update_issues
from .livetiming import EuroMotoLiveTiming, LiveTimingState
from .pdf_parser import EuroMotoPdfParser, _pdf_urls
from .results_index import ResultEvent, ResultsIndex, ResultsIndexClient, file_url
from .scraper import EuroMotoScraper, TrackEvent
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
    grid_info: dict[str, dict[str, Any]] = field(default_factory=dict)
    # class -> "race1"/"race2" -> parsed session (rows, fastest_lap, event …)
    race_results: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    # class -> parsed qualifying / superpole result of the latest weekend
    qualifying: dict[str, dict[str, Any]] = field(default_factory=dict)
    # class -> most recent published session of the current/latest weekend
    latest_session: dict[str, dict[str, Any]] = field(default_factory=dict)
    track_weather: dict[str, Any] = field(default_factory=dict)
    schedule: list[dict[str, Any]] = field(default_factory=list)
    # "website" = published for this weekend;
    # "fallback" = hardcoded template from an earlier event (provisional)
    schedule_source: str = "fallback"
    timetable_images: list[str] = field(default_factory=list)
    season: int = 0
    rider_entries: list[dict[str, Any]] = field(default_factory=list)
    live_timing: LiveTimingState | None = None
    last_updated: str | None = None
    # Diagnostics: what each source delivered on the last refresh
    sources: dict[str, Any] = field(default_factory=dict)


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


# Order in which sessions happen over a weekend (latest_session picks the last available)
_SESSION_ORDER = (
    "fp1", "fp2", "fp3", "practice", "q1", "q2", "qualifying",
    "superpole1", "superpole2", "warmup", "race1", "race2", "race3",
)
_SESSION_LABEL = {
    "fp1": "FP1", "fp2": "FP2", "fp3": "FP3", "practice": "Training (kombiniert)",
    "q1": "Q1", "q2": "Q2", "qualifying": "Qualifying (Q1+Q2)",
    "superpole1": "Superpole 1", "superpole2": "Superpole 2", "warmup": "Warm-up",
    "race1": "Race 1", "race2": "Race 2", "race3": "Race 3",
}
# Qualifying sessions that decide the grid, best first
_QUALI_KEYS = ("superpole2", "qualifying", "q2", "superpole1", "q1")
_RACE_KEYS = ("race1", "race2", "race3")


def _event_info(ev: ResultEvent) -> dict[str, Any]:
    return {
        "event": ev.track,
        "round": ev.round,
        "season": ev.season,
        "date_start": ev.date_start.date().isoformat(),
        "date_end": ev.date_end.date().isoformat(),
    }


def _enrich(rows: list[dict[str, Any]], lookup: dict[Any, dict[str, Any]]) -> list[dict[str, Any]]:
    """Fill bike/team/nation/photo from standings & rider pages by start number."""
    out = []
    for r in rows:
        extra = lookup.get(r.get("number")) or {}
        merged = dict(r)
        for k in ("bike", "team", "nation", "flag", "photo"):
            if not merged.get(k) and extra.get(k):
                merged[k] = extra[k]
        out.append(merged)
    return out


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
        self._results = ResultsIndexClient()
        self._pdf_cache: dict = {}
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

    @property
    def results_client(self) -> ResultsIndexClient:
        return self._results

    async def _async_update_data(self) -> EuroMotoData:
        session = self._get_session()
        scraper = EuroMotoScraper(session)
        pdf = EuroMotoPdfParser(session, self._pdf_cache)
        prev = self.data
        sources: dict[str, Any] = {}

        # ── 1. Calendar + results index (independent) ──────────────────────
        all_events, index = await asyncio.gather(
            _safe(scraper.fetch_calendar(), [], "Calendar fetch"),
            _safe(self._results.async_refresh(session), None, "Results index"),
        )
        if not all_events and prev:
            all_events = prev.all_events
        season = _active_season(all_events)
        calendar = _season_events(all_events, season)
        sources["calendar"] = {
            "events": len(all_events),
            "website_events": sum(1 for e in all_events if e.source == "website"),
            "website_events_season": sum(1 for e in calendar if e.source == "website"),
            "season": season,
        }
        sources["results_index"] = {
            "ok": index is not None and self._results.last_error is None,
            "error": self._results.last_error,
            "seasons": index.seasons() if index else [],
            "events": {k: len(v) for k, v in index.events.items()} if index else {},
        }

        classes = list(self._enabled_classes)

        # ── 2. Standings (auto-discovered; previous season until round 1) ──
        async def _standings(cls: str) -> tuple[list[dict[str, Any]], int]:
            for yr in (season, season - 1):
                path = index.standings.get(yr, {}).get(cls) if index else None
                if path:
                    rows = await pdf.fetch_standings_url(
                        file_url(path), index.sizes.get(path), self.hass
                    )
                    if rows:
                        return rows, yr
            # Index unavailable/incomplete: fall back to the known URL patterns
            for yr in (season, season - 1):
                for url in _pdf_urls(cls, yr):
                    rows = await pdf.fetch_standings_url(url, None, self.hass)
                    if rows:
                        return rows, yr
            return [], season

        standings_res = await asyncio.gather(
            *(_safe(_standings(c), ([], season), f"Standings {c}") for c in classes)
        )
        standings: dict[str, list[dict[str, Any]]] = {}
        standings_season: dict[str, int] = {}
        for cls, (rows, yr) in zip(classes, standings_res):
            # A transient fetch failure must not wipe data we already had.
            if not rows and prev and prev.standings.get(cls):
                rows = prev.standings[cls]
                yr = prev.standings_season.get(cls, yr)
            standings[cls] = rows
            standings_season[cls] = yr

        # ── 3. Rider entries (names, teams, photos – cached once successful) ─
        if not self._rider_entries_cache:
            self._rider_entries_cache = await _safe(
                scraper.fetch_rider_entries(), [], "Rider entries fetch"
            )
        rider_entries = self._rider_entries_cache
        sources["riders"] = len(rider_entries)

        # ── 4. Race results, qualifying, grid, latest session ───────────────
        race_results: dict[str, dict[str, dict[str, Any]]] = {}
        qualifying: dict[str, dict[str, Any]] = {}
        latest_session: dict[str, dict[str, Any]] = {}
        grid: dict[str, list[dict[str, Any]]] = {}
        grid_info: dict[str, dict[str, Any]] = {}
        if index:
            await asyncio.gather(*(
                _safe(
                    self._fetch_class_results(
                        pdf, index, cls, season, standings, rider_entries,
                        race_results, qualifying, latest_session, grid, grid_info,
                    ),
                    None, f"Results {cls}",
                )
                for cls in classes
            ))
        for cls in classes:
            if prev:
                race_results.setdefault(cls, prev.race_results.get(cls, {}))
                if cls not in qualifying and cls in prev.qualifying:
                    qualifying[cls] = prev.qualifying[cls]
                if cls not in grid and prev.grid.get(cls):
                    grid[cls] = prev.grid[cls]
                    grid_info[cls] = prev.grid_info.get(cls, {})
                if cls not in latest_session and cls in prev.latest_session:
                    latest_session[cls] = prev.latest_session[cls]
            grid.setdefault(cls, [])

        # ── 5. Track details (cached once scraped; next event re-checked for
        #       newly published timetable images) ──────────────────────────
        next_ev = _next_event(calendar)
        for event in all_events:
            slug = _track_slug(event)
            if not slug:
                continue
            refresh_next = (
                event is next_ev
                and (event.date_start.date() - today_local()).days <= 21
            )
            cached = self._track_details_cache.get(slug)
            if cached is not None and not refresh_next:
                event.details = cached
                continue
            scraped: dict[str, Any] = {}
            if event.season == season:
                scraped = await _safe(
                    scraper.fetch_track_details(slug), {}, f"Track details {slug}"
                )
            if not scraped and cached is not None:
                event.details = cached
                continue
            event.details = _merge_fallback(scraped, slug)
            if scraped:
                self._track_details_cache[slug] = event.details

        timetable_images: list[str] = []
        if next_ev and next_ev.details:
            imgs = next_ev.details.get("timetable_images") or []
            # Only trust images uploaded for this season (file names carry the year)
            timetable_images = [u for u in imgs if str(next_ev.season) in u] or []

        # ── 6. Weather (current + race weekend forecast) ────────────────────
        track_weather: dict[str, Any] = {}
        if next_ev:
            coord_key = _best_fallback_key(_track_slug(next_ev) or "", TRACK_COORDINATES)
            coords = TRACK_COORDINATES.get(coord_key) if coord_key else None
            if coords:
                track_weather = await _safe(
                    fetch_track_weather(
                        session, coords[0], coords[1], next_ev.name,
                        next_ev.date_start.date(), next_ev.date_end.date(),
                    ),
                    {}, f"Weather {next_ev.name}",
                )

        # ── 7. Refresh cadence + live timing ────────────────────────────────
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

        # ── 8. Timetable for the current/next weekend ───────────────────────
        schedule, schedule_source = await self._fetch_schedule(scraper, next_ev)

        data = EuroMotoData(
            calendar=calendar,
            all_events=all_events,
            standings=standings,
            standings_season=standings_season,
            grid=grid,
            grid_info=grid_info,
            race_results=race_results,
            qualifying=qualifying,
            latest_session=latest_session,
            track_weather=track_weather,
            schedule=schedule,
            schedule_source=schedule_source,
            timetable_images=timetable_images,
            season=season,
            rider_entries=rider_entries,
            live_timing=self._live_timing.state if self._live_timing else None,
            last_updated=datetime.now(timezone.utc).isoformat(),
            sources=sources,
        )
        if prev is not None:
            fire_data_events(self.hass, prev, data)
        update_issues(self.hass, data, self._results)
        return data

    async def _fetch_class_results(
        self,
        pdf: EuroMotoPdfParser,
        index: ResultsIndex,
        cls: str,
        season: int,
        standings: dict[str, list[dict[str, Any]]],
        rider_entries: list[dict[str, Any]],
        race_results: dict,
        qualifying: dict,
        latest_session: dict,
        grid: dict,
        grid_info: dict,
    ) -> None:
        lookup: dict[Any, dict[str, Any]] = {}
        for r in rider_entries:
            if r.get("class") in (None, cls):
                lookup.setdefault(r.get("number"), {}).update(
                    {k: v for k, v in r.items() if k in ("bike", "team", "photo")}
                )
        for r in standings.get(cls, []):
            lookup.setdefault(r.get("number"), {}).update(
                {k: v for k, v in r.items() if k in ("bike", "team", "nation", "flag") and v}
            )

        async def _session(path: str) -> dict[str, Any] | None:
            return await pdf.fetch_session_url(file_url(path), path, self.hass)

        # Latest weekend with any result for this class – this season, or the
        # previous one before the first race.
        ev = index.latest_event_with(season, cls, _SESSION_ORDER)
        if ev is None:
            ev = index.latest_event_with(season - 1, cls, _SESSION_ORDER)
        if ev is None:
            return
        sessions = ev.sessions.get(cls, {})
        info = _event_info(ev)

        # Race results (latest weekend that had a race)
        race_ev = index.latest_event_with(ev.season, cls, _RACE_KEYS) or ev
        race_sessions = race_ev.sessions.get(cls, {})
        res: dict[str, dict[str, Any]] = {}
        for key in _RACE_KEYS:
            path = race_sessions.get(key)
            if not path:
                continue
            parsed = await _session(path)
            if parsed and parsed.get("rows"):
                res[key] = {
                    **parsed, **_event_info(race_ev),
                    "rows": _enrich(parsed["rows"], lookup),
                    "pdf_url": file_url(path),
                }
        if res:
            race_results[cls] = res

        # Qualifying / Superpole of the latest weekend
        for key in _QUALI_KEYS:
            path = sessions.get(key)
            if not path:
                continue
            parsed = await _session(path)
            if parsed and parsed.get("rows"):
                qualifying[cls] = {
                    **parsed, **info, "session_key": key,
                    "session_label": _SESSION_LABEL.get(key, key),
                    "rows": _enrich(parsed["rows"], lookup),
                    "pdf_url": file_url(path),
                }
                break

        # Most recent session of that weekend (live-ish view during the weekend)
        for key in reversed(_SESSION_ORDER):
            path = sessions.get(key)
            if not path:
                continue
            parsed = await _session(path)
            if parsed and parsed.get("rows"):
                latest_session[cls] = {
                    **parsed, **info, "session_key": key,
                    "session_label": _SESSION_LABEL.get(key, key),
                    "rows": _enrich(parsed["rows"], lookup),
                    "pdf_url": file_url(path),
                }
                break

        # Starting grid: the next race of the weekend whose result isn't out
        # yet, else the most recent grid.
        grid_key = None
        for n in ("1", "2", "3"):
            if f"grid{n}" in sessions and f"race{n}" not in sessions:
                grid_key = f"grid{n}"
                break
        if grid_key is None:
            grid_key = next((k for k in ("grid3", "grid2", "grid1") if k in sessions), None)
        if grid_key:
            path = sessions[grid_key]
            rows = await pdf.fetch_grid_url(file_url(path), path, self.hass)
            if rows:
                grid[cls] = _enrich(rows, lookup)
                grid_info[cls] = {
                    **info, "race": f"Race {grid_key[-1]}", "pdf_url": file_url(path),
                }

    async def _fetch_schedule(
        self,
        scraper: EuroMotoScraper,
        event: TrackEvent | None,
    ) -> tuple[list[dict[str, Any]], str]:
        schedule: list[dict[str, Any]] = []
        source = "fallback"
        slug = (_track_slug(event) or "") if event else ""

        # The site only publishes timetables shortly before the weekend (as
        # images, occasionally as text) – don't fetch during the winter break.
        if event and (event.date_start.date() - today_local()).days <= 21:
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
        fire_live_events(self.hass, self.data.live_timing, state)
        self.data.live_timing = state
        self.async_set_updated_data(self.data)

    async def async_shutdown(self) -> None:
        if self._live_timing:
            await self._live_timing.async_stop()
        await super().async_shutdown()
