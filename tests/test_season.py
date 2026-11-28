"""Tests for multi-season calendar handling (Euro Moto 2026 → IDM 2027)."""
from __future__ import annotations

from datetime import date, datetime
from unittest.mock import patch

import pytest

from custom_components.euromoto import coordinator as coord_mod
from custom_components.euromoto.coordinator import (
    _active_season,
    _season_events,
    _started_rounds,
)
from custom_components.euromoto.scraper import (
    TrackEvent,
    _calendar_fallback,
    _parse_calendar,
    merge_calendars,
)
from custom_components.euromoto.util import series_name, slug_for_name


def _ev(start: str, end: str, name: str, source: str = "website") -> TrackEvent:
    return TrackEvent(
        name=name,
        date_start=datetime.fromisoformat(start),
        date_end=datetime.fromisoformat(end),
        track_url=None,
        country="DE",
        source=source,
    )


@pytest.fixture
def today(monkeypatch):
    def _set(d: date):
        monkeypatch.setattr(coord_mod, "today_local", lambda: d)
    return _set


class TestSeriesName:
    def test_2026_is_euro_moto(self):
        assert series_name(2026) == "Euro Moto"

    def test_2027_is_idm(self):
        assert series_name(2027) == "IDM"
        assert series_name(2028) == "IDM"


class TestSlugForName:
    @pytest.mark.parametrize("name,slug", [
        ("DEKRA Lausitzring", "lausitzring"),
        ("Brno (CZ)", "bruenn"),
        ("Brünn", "bruenn"),
        ("Motorsport Arena Oschersleben", "oschersleben"),
        ("TT Circuit Assen", "assen"),
        ("Nürburgring", "nuerburgring"),
        ("Autodrom Most", "most"),
        ("Hockenheimring", "hockenheim"),
    ])
    def test_known_tracks(self, name, slug):
        assert slug_for_name(name) == slug

    def test_unknown(self):
        assert slug_for_name("Mondbasis Alpha") is None


class TestMergeCalendars:
    def test_stale_site_gets_next_season_from_fallback(self):
        """Site still shows 2026 only → 2027 must come from the fallback."""
        scraped = [_ev("2026-05-08", "2026-05-10", "Sachsenring")]
        merged = merge_calendars(scraped, _calendar_fallback())
        seasons = {e.season for e in merged}
        assert seasons == {2026, 2027}
        # site wins for 2026 – no duplicate fallback events for that season
        assert sum(1 for e in merged if e.season == 2026) == 1
        assert sum(1 for e in merged if e.season == 2027) == 7

    def test_site_wins_for_season_it_lists(self):
        scraped = [_ev("2027-05-14", "2027-05-16", "Oschersleben")]
        merged = merge_calendars(scraped, _calendar_fallback())
        s27 = [e for e in merged if e.season == 2027]
        assert len(s27) == 1 and s27[0].source == "website"

    def test_empty_site(self):
        merged = merge_calendars([], _calendar_fallback())
        assert len(merged) == 14

    def test_sorted(self):
        merged = merge_calendars([], _calendar_fallback())
        assert merged == sorted(merged, key=lambda e: e.date_start)


class TestFallback2027:
    def test_dates(self):
        s27 = [e for e in _calendar_fallback() if e.season == 2027]
        assert [e.slug for e in s27] == [
            "oschersleben", "bruenn", "most", "lausitzring",
            "assen", "nuerburgring", "hockenheim",
        ]
        assert s27[0].date_start == datetime(2027, 5, 14)
        assert s27[2].date_start == datetime(2027, 6, 18)  # Most moved forward
        assert s27[-1].date_end == datetime(2027, 9, 26)


class TestActiveSeason:
    def test_off_season_points_to_next_year(self, today):
        today(date(2026, 11, 28))
        assert _active_season(_calendar_fallback()) == 2027

    def test_during_season(self, today):
        today(date(2026, 7, 1))
        assert _active_season(_calendar_fallback()) == 2026

    def test_nothing_upcoming_uses_latest(self, today):
        today(date(2030, 1, 1))
        assert _active_season(_calendar_fallback()) == 2027

    def test_rounds_are_per_season(self, today):
        today(date(2026, 11, 28))
        events = _season_events(_calendar_fallback(), 2027)
        assert [e.round for e in events] == list(range(1, 8))
        assert events[0].name == "Oschersleben"

    def test_started_rounds(self, today):
        today(date(2027, 6, 19))
        events = _season_events(_calendar_fallback(), 2027)
        assert _started_rounds(events) == [3, 2, 1]

    def test_no_started_rounds_pre_season(self, today):
        today(date(2026, 11, 28))
        events = _season_events(_calendar_fallback(), 2027)
        assert _started_rounds(events) == []


class TestCalendarParsingRobustness:
    def test_wrapper_div_does_not_swallow_events(self):
        html = """
        <div class="wrapper">
          <div class="ev">14.05.-16.05.2027 Oschersleben</div>
          <div class="ev">28.05.-30.05.2027 Brünn (CZ)</div>
        </div>"""
        events = _parse_calendar(html)
        assert [e.name for e in events] == ["Oschersleben", "Brünn"]
        assert events[0].slug == "oschersleben"

    def test_long_ranges_are_rejected(self):
        html = '<div class="x">Vorverkauf 01.01.-30.04.2027 Tickets</div>'
        assert _parse_calendar(html) == []

    def test_unlinked_event_gets_track_url(self):
        html = '<div class="ev">23.07.-25.07.2027 DEKRA Lausitzring</div>'
        events = _parse_calendar(html)
        assert events[0].track_url.endswith("/strecke/lausitzring/")
