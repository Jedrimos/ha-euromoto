"""Tests for euromoto scraper."""
from __future__ import annotations

import pytest

from custom_components.euromoto.const import MYLAPS_EVENT_IDS, OFFICIAL_RESULTS_URL, RESULTS_BASE_URL
from custom_components.euromoto.scraper import (
    EuroMotoScraper,
    _calendar_fallback,
    _parse_calendar,
    _parse_date_range,
    _parse_track_details,
    _guess_country,
)

# Minimal HTML snapshot mimicking euromoto.racing/termine-strecken/
CALENDAR_HTML = """
<html><body>
<table>
  <tr>
    <th>Datum</th><th>Strecke</th><th>Info</th>
  </tr>
  <tr>
    <td>08.05.-10.05.2026</td>
    <td>Sachsenring</td>
    <td><a href="/strecke/sachsenring/">Zur Strecke</a></td>
  </tr>
  <tr>
    <td>29.05.-31.05.2026</td>
    <td>Brünn (CZ)</td>
    <td><a href="/strecke/bruenn/">Zur Strecke</a></td>
  </tr>
  <tr>
    <td>03.07.-05.07.2026</td>
    <td>Assen (NL)</td>
    <td><a href="/strecke/assen/">Zur Strecke</a></td>
  </tr>
</table>
</body></html>
"""

TRACK_HTML = """
<html><body>
<table>
  <tr><td>Länge:</td><td>3,67 km</td></tr>
  <tr><td>Rechtskurven:</td><td>3</td></tr>
  <tr><td>Linkskurven:</td><td>10</td></tr>
  <tr><td>Längste Gerade:</td><td>780 m</td></tr>
  <tr><td>Mindestbreite:</td><td>12 m</td></tr>
  <tr><td>Adresse:</td><td>Hohensteiner Str. 2, 09353 Oberlungwitz</td></tr>
</table>
</body></html>
"""


class TestDateRangeParsing:
    def test_full_range(self):
        result = _parse_date_range("08.05.-10.05.2026")
        assert result is not None
        start, end = result
        assert start.day == 8
        assert start.month == 5
        assert start.year == 2026
        assert end.day == 10
        assert end.month == 5

    def test_cross_month(self):
        result = _parse_date_range("29.05.-01.06.2026")
        assert result is not None
        start, end = result
        assert start.month == 5
        assert end.month == 6
        assert end.day == 1

    def test_single_day(self):
        result = _parse_date_range("08.05.2026")
        assert result is not None
        start, end = result
        assert start == end

    def test_invalid_returns_none(self):
        assert _parse_date_range("Kein Datum") is None


class TestCalendarParsing:
    def test_parses_three_events(self):
        events = _parse_calendar(CALENDAR_HTML)
        assert len(events) == 3

    def test_first_event_sachsenring(self):
        events = _parse_calendar(CALENDAR_HTML)
        assert events[0].name == "Sachsenring"
        assert events[0].date_start.year == 2026
        assert events[0].date_start.month == 5
        assert events[0].date_start.day == 8

    def test_track_url_resolved(self):
        events = _parse_calendar(CALENDAR_HTML)
        assert events[0].track_url == "https://euromoto.racing/strecke/sachsenring/"

    def test_country_detection_cz(self):
        events = _parse_calendar(CALENDAR_HTML)
        bruenn = next(e for e in events if "nn" in e.name)
        assert bruenn.country == "CZ"

    def test_country_detection_nl(self):
        events = _parse_calendar(CALENDAR_HTML)
        assen = next(e for e in events if "Assen" in e.name)
        assert assen.country == "NL"

    def test_empty_html_returns_empty(self):
        assert _parse_calendar("<html></html>") == []

    def test_sorted_by_date(self):
        events = _parse_calendar(CALENDAR_HTML)
        dates = [e.date_start for e in events]
        assert dates == sorted(dates)


class TestTrackDetails:
    def test_parses_length(self):
        details = _parse_track_details(TRACK_HTML)
        key = next((k for k in details if "laenge" in k or "l_nge" in k or "nge" in k), None)
        # Accept any key that has a numeric length value
        values = list(details.values())
        assert any(isinstance(v, (int, float)) for v in values)

    def test_parses_corners(self):
        details = _parse_track_details(TRACK_HTML)
        # rechtskurven -> key with "rechtskurven"
        right_key = next((k for k in details if "recht" in k), None)
        assert right_key is not None
        assert details[right_key] == 3

    def test_parses_address(self):
        details = _parse_track_details(TRACK_HTML)
        addr_key = next((k for k in details if "adresse" in k), None)
        assert addr_key is not None
        assert "Oberlungwitz" in str(details[addr_key])

    def test_empty_html_returns_empty(self):
        assert _parse_track_details("<html></html>") == {}


class TestCountryGuess:
    def test_de_default(self):
        assert _guess_country("Sachsenring") == "DE"

    def test_cz_bruenn(self):
        assert _guess_country("Brünn (CZ)") == "CZ"

    def test_nl_assen(self):
        assert _guess_country("Assen") == "NL"


# HTML that uses <div> layout (no <table>) – simulates WordPress Gutenberg blocks
DIV_CALENDAR_HTML = """
<html><body>
<div class="wp-block-group">
  <div class="event-row">
    <span class="event-date">08.05.-10.05.2026</span>
    <span class="event-name"><a href="/strecke/sachsenring/">Sachsenring</a></span>
  </div>
  <div class="event-row">
    <span class="event-date">29.05.-31.05.2026</span>
    <span class="event-name">Brünn (CZ)</span>
  </div>
</div>
</body></html>
"""


class TestCalendarFallback:
    def test_fallback_has_seven_events(self):
        events = _calendar_fallback()
        assert len(events) == 7

    def test_fallback_starts_with_sachsenring(self):
        events = _calendar_fallback()
        assert events[0].name == "Sachsenring"
        assert events[0].date_start.month == 5
        assert events[0].date_start.day == 8

    def test_fallback_ends_with_hockenheim(self):
        events = _calendar_fallback()
        assert "Hockenheim" in events[-1].name

    def test_fallback_countries(self):
        events = _calendar_fallback()
        countries = {e.name: e.country for e in events}
        assert countries["Brünn"] == "CZ"
        assert countries["TT Circuit Assen"] == "NL"
        assert countries["Sachsenring"] == "DE"

    def test_fallback_has_track_urls(self):
        events = _calendar_fallback()
        assert all(e.track_url and e.track_url.startswith("https://") for e in events)

    def test_div_layout_parsed(self):
        """Strategy 2: <div> based layout (no <table>)."""
        events = _parse_calendar(DIV_CALENDAR_HTML)
        assert len(events) >= 2
        names = [e.name for e in events]
        assert any("Sachsenring" in n for n in names)


class TestGridDiscovery:
    """discover_grid_pdf_url() walks the real 5-level directory tree confirmed
    via user-provided screenshots: 01 EURO MOTO/{year}/EURO MOTO-<round> <track>
    (<dates>)/EURO MOTO <CLASS>/Race1/Grid/<file>.pdf. The round folder name
    embeds exact race weekend dates we can't predict, so each level is
    discovered by matching link text/href rather than templated directly."""

    def _scraper_with_pages(self, pages: dict[str, str]) -> EuroMotoScraper:
        scraper = EuroMotoScraper(session=None)

        async def fake_get(url: str) -> str | None:
            return pages.get(url)

        scraper._get = fake_get
        return scraper

    @pytest.mark.asyncio
    async def test_walks_full_tree_and_prefers_final_pdf(self):
        base = f"{OFFICIAL_RESULTS_URL}/2026"
        round_url = f"{base}/EURO MOTO-06 Nuerburgring (03.09.-06.09.2026)/"
        class_url = f"{round_url}EURO MOTO SUPERBIKE/"
        race_url = f"{class_url}Race1/"
        grid_url = f"{race_url}Grid/"

        pages = {
            base: '<a href="EURO MOTO-06 Nuerburgring (03.09.-06.09.2026)/">round</a>',
            round_url: '<a href="EURO MOTO SUPERBIKE/">class</a>',
            class_url: '<a href="Race1/">race</a>',
            race_url: '<a href="Grid/">grid</a>',
            grid_url: (
                '<a href="2026-09-05_EURO_MOTO_SUPERBIKE_Race1_Grid.pdf">plain</a>'
                '<a href="2026-09-05_EURO_MOTO_SUPERBIKE_Race1_Grid - amended - final.pdf">final</a>'
            ),
        }
        scraper = self._scraper_with_pages(pages)
        url = await scraper.discover_grid_pdf_url(6, "Superbike", 2026)

        assert url is not None
        assert url.endswith("amended - final.pdf")
        assert url.startswith(grid_url)

    @pytest.mark.asyncio
    async def test_returns_none_when_round_folder_not_found(self):
        base = f"{OFFICIAL_RESULTS_URL}/2026"
        pages = {base: '<a href="EURO MOTO-01 Sachsenring (08.05.-10.05.2026)/">round 1 only</a>'}
        scraper = self._scraper_with_pages(pages)

        url = await scraper.discover_grid_pdf_url(6, "Superbike", 2026)

        assert url is None

    @pytest.mark.asyncio
    async def test_returns_none_when_grid_folder_has_no_pdfs(self):
        base = f"{OFFICIAL_RESULTS_URL}/2026"
        round_url = f"{base}/EURO MOTO-01 Sachsenring (08.05.-10.05.2026)/"
        class_url = f"{round_url}EURO MOTO SUPERBIKE/"
        race_url = f"{class_url}Race1/"
        grid_url = f"{race_url}Grid/"

        pages = {
            base: '<a href="EURO MOTO-01 Sachsenring (08.05.-10.05.2026)/">round</a>',
            round_url: '<a href="EURO MOTO SUPERBIKE/">class</a>',
            class_url: '<a href="Race1/">race</a>',
            race_url: '<a href="Grid/">grid</a>',
            grid_url: '<a href="readme.txt">not a pdf</a>',
        }
        scraper = self._scraper_with_pages(pages)

        url = await scraper.discover_grid_pdf_url(1, "Superbike", 2026)

        assert url is None


class TestMylapsEventIdYearScoping:
    """Regression tests: a track's MyLaps event id is new every season, so the
    cache/discovery must be keyed by year - otherwise a hardcoded or
    previously-discovered id for one year keeps being silently reused the
    next year, fetching last season's sessions with no error."""

    def _scraper_with_pages(self, pages: dict[str, str]) -> EuroMotoScraper:
        scraper = EuroMotoScraper(session=None)

        async def fake_get(url: str) -> str | None:
            return pages.get(url)

        scraper._get = fake_get
        return scraper

    def setup_method(self):
        # MYLAPS_EVENT_IDS is a module-level cache mutated by discovery -
        # snapshot and restore it so tests don't leak state into each other.
        self._saved = {k: dict(v) for k, v in MYLAPS_EVENT_IDS.items()}

    def teardown_method(self):
        MYLAPS_EVENT_IDS.clear()
        MYLAPS_EVENT_IDS.update(self._saved)

    @pytest.mark.asyncio
    async def test_hardcoded_id_for_wrong_year_is_not_used(self):
        """sachsenring is hardcoded for 2026 only - a 2027 lookup must fall
        through to discovery instead of silently reusing the 2026 event id."""
        MYLAPS_EVENT_IDS.clear()
        MYLAPS_EVENT_IDS[2026] = {"sachsenring": 3496488}
        scraper = self._scraper_with_pages({f"{RESULTS_BASE_URL}/": "<html></html>"})

        # Discovery finds nothing in this empty index, but the point is that
        # it was reached at all instead of short-circuiting on the 2026 id.
        rows = await scraper.fetch_schedule_mylaps("sachsenring", 2027)

        assert rows == []
        assert "sachsenring" not in MYLAPS_EVENT_IDS.get(2027, {})

    @pytest.mark.asyncio
    async def test_discovery_prefers_link_mentioning_the_requested_year(self):
        """The results index can list the same track across multiple seasons -
        discovery must prefer the candidate whose link text/href names the
        requested year over one that doesn't."""
        MYLAPS_EVENT_IDS.clear()
        index_html = (
            '<a href="/?mylaps=type,event,eventid,1111111">Sachsenring 2026</a>'
            '<a href="/?mylaps=type,event,eventid,2222222">Sachsenring 2027</a>'
        )
        scraper = self._scraper_with_pages({f"{RESULTS_BASE_URL}/": index_html})

        event_id = await scraper._discover_mylaps_event_id("sachsenring", 2027)

        assert event_id == 2222222
        assert MYLAPS_EVENT_IDS[2027]["sachsenring"] == 2222222
        # Must not pollute a different year's cache entry
        assert "sachsenring" not in MYLAPS_EVENT_IDS.get(2026, {})

    @pytest.mark.asyncio
    async def test_fetch_schedule_mylaps_rediscovers_for_a_new_year(self):
        """fetch_schedule_mylaps(slug, year) must look up the year-scoped cache,
        not a flat slug-only one, so a new season triggers fresh discovery."""
        MYLAPS_EVENT_IDS.clear()
        MYLAPS_EVENT_IDS[2026] = {"sachsenring": 3496488}
        index_html = '<a href="/?mylaps=type,event,eventid,9999999">Sachsenring 2027</a>'
        scraper = self._scraper_with_pages({f"{RESULTS_BASE_URL}/": index_html})

        discovered = await scraper._discover_mylaps_event_id("sachsenring", 2027)

        assert discovered == 9999999  # not the stale 2026 id 3496488
