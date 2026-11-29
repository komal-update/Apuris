from datetime import UTC, date, datetime

import pytest
from relay_ml.sla import add_business_minutes, business_minutes_between


@pytest.mark.parametrize(
    ("timezone", "start", "schedule", "expected"),
    [
        (
            "Asia/Kolkata",
            datetime(2026, 1, 5, 8, tzinfo=UTC),
            {"mon": [{"start": "09:00", "end": "17:00"}]},
            datetime(2026, 1, 5, 10, tzinfo=UTC),
        ),
        (
            "America/New_York",
            datetime(2026, 3, 8, 6, tzinfo=UTC),
            {"sun": [{"start": "01:00", "end": "04:00"}]},
            datetime(2026, 3, 8, 8, tzinfo=UTC),
        ),
        (
            "America/New_York",
            datetime(2026, 11, 1, 5, tzinfo=UTC),
            {"sun": [{"start": "01:00", "end": "02:00"}]},
            datetime(2026, 11, 1, 7, tzinfo=UTC),
        ),
    ],
)
def test_add_business_minutes_handles_timezones_and_dst(timezone, start, schedule, expected):
    assert add_business_minutes(start, 120, timezone=timezone, weekly_schedule=schedule) == expected


def test_add_business_minutes_skips_holidays_and_weekends():
    result = add_business_minutes(
        datetime(2026, 1, 2, 16, tzinfo=UTC),
        120,
        timezone="UTC",
        weekly_schedule={
            "mon": [{"start": "09:00", "end": "17:00"}],
            "tue": [{"start": "09:00", "end": "17:00"}],
            "wed": [{"start": "09:00", "end": "17:00"}],
            "thu": [{"start": "09:00", "end": "17:00"}],
            "fri": [{"start": "09:00", "end": "17:00"}],
        },
        holidays={date(2026, 1, 5)},
    )
    assert result == datetime(2026, 1, 6, 10, tzinfo=UTC)


def test_overnight_schedule_and_business_minutes_between():
    schedule = {"fri": [{"start": "22:00", "end": "02:00"}]}
    start = datetime(2026, 1, 3, 0, tzinfo=UTC)
    due = add_business_minutes(start, 90, timezone="UTC", weekly_schedule=schedule)
    assert due == datetime(2026, 1, 3, 1, 30, tzinfo=UTC)
    assert business_minutes_between(start, due, timezone="UTC", weekly_schedule=schedule) == 90


def test_invalid_inputs_are_rejected():
    with pytest.raises(ValueError, match="unknown time zone"):
        add_business_minutes(
            datetime(2026, 1, 1, tzinfo=UTC),
            1,
            timezone="not/a-timezone",
            weekly_schedule={},
        )
    with pytest.raises(ValueError, match="timezone-aware"):
        add_business_minutes(
            datetime(2026, 1, 1), 1, timezone="UTC", weekly_schedule={}
        )
