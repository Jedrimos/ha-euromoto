"""Repairs issues: tell the user when a data source breaks instead of going quiet."""
from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .util import today_local

if TYPE_CHECKING:
    from .coordinator import EuroMotoData
    from .results_index import ResultsIndexClient

ISSUE_RESULTS_UNREACHABLE = "results_unreachable"
ISSUE_RESULTS_MISSING = "results_missing"
ISSUE_CALENDAR_FALLBACK = "calendar_fallback"

# Results normally appear within hours; allow a few days before complaining
_RESULTS_GRACE = timedelta(days=3)


def _set(hass: HomeAssistant, issue_id: str, active: bool, placeholders: dict | None = None) -> None:
    if active:
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=issue_id,
            translation_placeholders=placeholders or {},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue_id)


def update_issues(hass: HomeAssistant, data: EuroMotoData, results: ResultsIndexClient) -> None:
    today = today_local()

    # 1. Results server unreachable for a while (3 refreshes ≈ 1.5–18 h)
    _set(
        hass,
        ISSUE_RESULTS_UNREACHABLE,
        results.consecutive_failures >= 3,
        {"error": results.last_error or "-"},
    )

    # 2. A weekend of the active season ended a few days ago, but the results
    #    server has no folder for it → folder naming probably changed.
    idx = results.index
    missing = []
    if idx is not None:
        known = {(e.season, e.date_start.date()) for evs in idx.events.values() for e in evs}
        known_rounds = {(e.season, e.round) for evs in idx.events.values() for e in evs}
        for ev in data.calendar:
            if ev.date_end.date() + _RESULTS_GRACE > today:
                continue
            if (ev.season, ev.round) in known_rounds:
                continue
            # tolerate a different start day (e.g. Thursday test day included)
            if any(s == ev.season and abs((d - ev.date_start.date()).days) <= 2 for s, d in known):
                continue
            missing.append(ev.name)
    _set(hass, ISSUE_RESULTS_MISSING, bool(missing), {"events": ", ".join(missing)})

    # 3. During the season, the website calendar couldn't be read at all and
    #    the hardcoded dates are used (they may be outdated).
    season_running = any(
        e.date_start.date() - timedelta(days=30) <= today <= e.date_end.date()
        for e in data.calendar
    )
    website_events = data.sources.get("calendar", {}).get("website_events_season", 0)
    _set(
        hass,
        ISSUE_CALENDAR_FALLBACK,
        season_running and website_events == 0,
        {"season": str(data.season)},
    )
