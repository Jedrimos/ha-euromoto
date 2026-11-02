"""Tests for EuroMotoCoordinator's season-rollover cache invalidation.

HA runs for months without a restart, so if nothing ever invalidated the
rider-entries / track-details caches, they'd keep serving a past season's
data forever once the calendar year rolls over - this is the regression
these tests guard against.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.euromoto.coordinator import EuroMotoCoordinator


class _FakeHass:
    pass


def _make_coordinator() -> EuroMotoCoordinator:
    co = EuroMotoCoordinator(_FakeHass(), ["Superbike"], [], "c1")
    co._get_session = MagicMock(return_value=MagicMock())  # never touched - all fetches are mocked
    return co


@pytest.mark.asyncio
async def test_first_run_populates_cache_year():
    """A fresh coordinator (never updated) has no cache_year yet; the first
    _async_update_data() call must stamp it with the current season."""
    co = _make_coordinator()

    with patch(
        "custom_components.euromoto.coordinator.EuroMotoScraper"
    ) as MockScraper, patch(
        "custom_components.euromoto.coordinator.EuroMotoPdfParser"
    ) as MockPdfParser:
        MockScraper.return_value.fetch_calendar = AsyncMock(return_value=[])
        MockScraper.return_value.fetch_rider_entries = AsyncMock(return_value=[{"number": 1}])
        MockPdfParser.return_value.fetch_standings = AsyncMock(return_value=[])
        MockPdfParser.return_value.fetch_starting_grid = AsyncMock(return_value=[])

        data = await co._async_update_data()

    assert co._cache_year == data.season
    assert co._rider_entries_cache == [{"number": 1}]


@pytest.mark.asyncio
async def test_season_rollover_clears_stale_caches():
    """Simulate a coordinator that last updated in a past season (as if HA
    had been running since then without a restart): on the next refresh,
    both caches must be cleared and re-fetched for the new season, not
    keep serving the old season's cached data."""
    co = _make_coordinator()

    # Simulate state left over from a past season's successful fetches
    co._cache_year = 2020
    co._track_details_cache = {"sachsenring": {"laenge": 1.0, "adresse": "stale 2020 address"}}
    co._rider_entries_cache = [{"number": 99, "name": "Stale 2020 Rider"}]

    with patch(
        "custom_components.euromoto.coordinator.EuroMotoScraper"
    ) as MockScraper, patch(
        "custom_components.euromoto.coordinator.EuroMotoPdfParser"
    ) as MockPdfParser:
        MockScraper.return_value.fetch_calendar = AsyncMock(return_value=[])
        fresh_riders = [{"number": 1, "name": "Fresh Current-Season Rider"}]
        MockScraper.return_value.fetch_rider_entries = AsyncMock(return_value=fresh_riders)
        MockPdfParser.return_value.fetch_standings = AsyncMock(return_value=[])
        MockPdfParser.return_value.fetch_starting_grid = AsyncMock(return_value=[])

        data = await co._async_update_data()

        # Rider entries must have been re-fetched (cache was cleared, so the
        # "if not self._rider_entries_cache" guard let the fetch happen again)
        MockScraper.return_value.fetch_rider_entries.assert_called_once()

    assert co._cache_year == data.season
    assert co._cache_year != 2020
    assert co._rider_entries_cache == fresh_riders
    assert "sachsenring" not in co._track_details_cache


@pytest.mark.asyncio
async def test_same_season_refresh_keeps_cache_without_refetching():
    """Within the same season, a cache that's already populated must NOT be
    wiped on every refresh - only a year change should trigger a reset."""
    co = _make_coordinator()
    import datetime as dt

    this_year = dt.date.today().year
    co._cache_year = this_year
    cached_riders = [{"number": 42, "name": "Already Cached This Season"}]
    co._rider_entries_cache = cached_riders

    with patch(
        "custom_components.euromoto.coordinator.EuroMotoScraper"
    ) as MockScraper, patch(
        "custom_components.euromoto.coordinator.EuroMotoPdfParser"
    ) as MockPdfParser:
        MockScraper.return_value.fetch_calendar = AsyncMock(return_value=[])
        MockScraper.return_value.fetch_rider_entries = AsyncMock(
            return_value=[{"number": 1, "name": "Should Not Be Used"}]
        )
        MockPdfParser.return_value.fetch_standings = AsyncMock(return_value=[])
        MockPdfParser.return_value.fetch_starting_grid = AsyncMock(return_value=[])

        await co._async_update_data()

        MockScraper.return_value.fetch_rider_entries.assert_not_called()

    assert co._rider_entries_cache == cached_riders
