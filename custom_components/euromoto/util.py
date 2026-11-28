"""Small shared helpers (time zone, series naming, track slug matching)."""
from __future__ import annotations

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .const import KNOWN_TRACK_SLUGS, SERIES_NAME_BY_YEAR, SERIES_NAME_DEFAULT, TRACK_SLUG_ALIASES

# All race weekends (DE, CZ, NL) run on Central European time; the published
# timetables are local track time, so every "now" comparison uses this zone
# instead of whatever time zone the HA host happens to be configured with.
TRACK_TZ = ZoneInfo("Europe/Berlin")


def now_local() -> datetime:
    """Current wall-clock time at the tracks, as a naive datetime."""
    return datetime.now(TRACK_TZ).replace(tzinfo=None)


def today_local() -> date:
    return now_local().date()


def series_name(year: int | None) -> str:
    """Series branding for a season: 'Euro Moto' in 2026, 'IDM' otherwise."""
    if year is None:
        return SERIES_NAME_DEFAULT
    return SERIES_NAME_BY_YEAR.get(year, SERIES_NAME_DEFAULT)


def _normalise(text: str) -> str:
    text = (
        text.lower()
        .replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    )
    return re.sub(r"[^a-z0-9]", "", text)


def slug_for_name(name: str) -> str | None:
    """Map a free-text track name ('DEKRA Lausitzring', 'Brno (CZ)') to a known slug."""
    norm = _normalise(name)
    if not norm:
        return None
    for alias, slug in TRACK_SLUG_ALIASES.items():
        if _normalise(alias) in norm:
            return slug
    for slug in KNOWN_TRACK_SLUGS:
        if _normalise(slug) in norm:
            return slug
    return None
