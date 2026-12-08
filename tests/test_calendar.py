"""Calendar queries use exclusive overlap boundaries."""
from datetime import datetime
from types import SimpleNamespace

import pytest

from custom_components.euromoto.calendar import EuroMotoCalendar
from custom_components.euromoto.scraper import TrackEvent
from custom_components.euromoto.util import TRACK_TZ


@pytest.mark.asyncio
async def test_events_at_window_boundaries(monkeypatch):
    friday = datetime(2026, 12, 4, tzinfo=TRACK_TZ)
    saturday = datetime(2026, 12, 5, tzinfo=TRACK_TZ)
    monday = datetime(2026, 12, 7, tzinfo=TRACK_TZ)
    monkeypatch.setattr("custom_components.euromoto.calendar.today_local", friday.date)
    race = TrackEvent("Track", friday, datetime(2026, 12, 6), None, None)
    calendar = object.__new__(EuroMotoCalendar)
    calendar._only_classes = None
    calendar.coordinator = SimpleNamespace(
        data=SimpleNamespace(
            all_events=[race],
            schedule_source="official",
            schedule=[{
                "day": "saturday", "time_start": "10:00", "time_end": "11:00",
                "session": "Race 1", "cls": "SBK",
            }],
        )
    )
    before_race = await calendar.async_get_events(None, friday.replace(day=3), friday)
    after_weekend = await calendar.async_get_events(None, monday, monday.replace(day=8))
    before_session = await calendar.async_get_events(None, saturday, saturday.replace(hour=10))
    during_session = await calendar.async_get_events(
        None, saturday.replace(hour=10), saturday.replace(hour=11)
    )
    after_session = await calendar.async_get_events(
        None, saturday.replace(hour=11), saturday.replace(hour=12)
    )
    assert before_race == after_weekend == []
    assert len(before_session) == len(after_session) == 1
    assert len(during_session) == 2
