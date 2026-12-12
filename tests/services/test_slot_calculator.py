
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from app.services.slot_calculator import (
    TimeWindow,
    build_windows,
    calculate_free_slots,
    day_block_reason,
    overlaps,
)


IST = ZoneInfo("Asia/Kolkata")
TARGET_DATE = date(2026, 12, 14)  # Monday

WORKING_RANGES = [
    {"start": "09:00", "end": "12:00"},
]


def local_time(hour: int, minute: int = 0) -> datetime:
    return datetime(
        2026, 12, 14, hour, minute, tzinfo=IST
    )


def calculate(
    *,
    duration: int = 30,
    now: datetime | None = None,
    working_ranges=None,
    break_times=None,
    booked_windows=None,
    **kwargs,
):
    return calculate_free_slots(
        target_date=TARGET_DATE,
        timezone="Asia/Kolkata",
        working_ranges=(
            WORKING_RANGES if working_ranges is None else working_ranges
        ),
        duration_minutes=duration,
        break_times=break_times or [],
        booked_windows=booked_windows or [],
        now=now or datetime(2026, 12, 14, 8, 0, tzinfo=IST),
        **kwargs,
    )


def test_generates_eleven_slots_for_three_hour_range():
    slots = calculate()

    assert len(slots) == 11
    assert slots[0] == local_time(9, 0)
    assert slots[-1] == local_time(11, 30)
    assert local_time(11, 45) not in slots


def test_break_removes_overlapping_candidate_slots():
    slots = calculate(
        break_times=[
            {
                "days": ["monday"],
                "start": "10:00",
                "end": "10:30",
                "label": "Lunch",
            }
        ]
    )

    assert local_time(9, 30) in slots
    assert local_time(9, 45) not in slots
    assert local_time(10, 0) not in slots
    assert local_time(10, 15) not in slots
    assert local_time(10, 30) in slots


def test_existing_booking_blocks_overlapping_slots_only():
    booking = TimeWindow(
        start=local_time(9, 0),
        end=local_time(9, 30),
    )

    slots = calculate(booked_windows=[booking])

    assert local_time(9, 0) not in slots
    assert local_time(9, 15) not in slots
    assert local_time(9, 30) in slots


def test_back_to_back_booking_is_allowed():
    first = TimeWindow(
        start=local_time(9, 0),
        end=local_time(9, 30),
    )
    second = TimeWindow(
        start=local_time(9, 30),
        end=local_time(10, 0),
    )

    assert overlaps(first, second) is False


def test_multiple_working_ranges_do_not_create_gap_slots():
    ranges = [
        {"start": "09:00", "end": "12:00"},
        {"start": "14:00", "end": "17:00"},
    ]

    slots = calculate(
        working_ranges=ranges,
    )

    assert local_time(11, 30) in slots
    assert local_time(11, 45) not in slots
    assert local_time(12, 0) not in slots
    assert local_time(13, 45) not in slots
    assert local_time(14, 0) in slots
    assert local_time(16, 30) in slots


def test_duration_longer_than_working_range_returns_no_slots():
    slots = calculate(duration=181)

    assert slots == []


def test_today_respects_thirty_minute_lead_time():
    slots = calculate(
        now=local_time(10, 7),
    )

    assert slots
    assert slots[0] == local_time(10, 45)

    assert all(
        slot >= local_time(10, 37)
        for slot in slots
    )


@pytest.mark.parametrize(
    ("overrides", "expected_reason"),
    [
        ({"is_active": False}, "inactive"),
        ({"on_leave": True}, "on_leave"),
        (
            {
                "leaves": [
                    {
                        "start_date": "2026-12-14",
                        "end_date": "2026-12-16",
                    }
                ]
            },
            "leave",
        ),
        ({"working_ranges": []}, "not_working"),
        (
            {
                "bookings_count": 5,
                "max_patient_per_day": 5,
            },
            "daily_limit",
        ),
    ],
)
def test_day_blockers_return_reason_and_no_slots(
    overrides,
    expected_reason,
):
    working_ranges = overrides.pop(
        "working_ranges",
        WORKING_RANGES,
    )

    reason = day_block_reason(
        target_date=TARGET_DATE,
        is_active=overrides.get("is_active", True),
        on_leave=overrides.get("on_leave", False),
        leaves=overrides.get("leaves"),
        working_ranges=working_ranges,
        bookings_count=overrides.get("bookings_count", 0),
        max_patient_per_day=overrides.get("max_patient_per_day"),
    )

    assert reason == expected_reason

    slots = calculate(
        working_ranges=working_ranges,
        **overrides,
    )

    assert slots == []


def test_utc_booking_is_converted_to_doctor_timezone():
    booking = TimeWindow(
        start=datetime(
            2026, 12, 14, 3, 30,
            tzinfo=ZoneInfo("UTC"),
        ),
        end=datetime(
            2026, 12, 14, 4, 0,
            tzinfo=ZoneInfo("UTC"),
        ),
    )

    slots = calculate(booked_windows=[booking])

    assert local_time(9, 0) not in slots
    assert local_time(9, 15) not in slots
    assert local_time(9, 30) in slots


def test_slot_ending_exactly_at_working_range_end_is_allowed():
    slots = calculate(duration=30)

    assert local_time(11, 30) in slots


def test_slot_exceeding_working_range_by_one_minute_is_excluded():
    slots = calculate(duration=31)

    assert local_time(11, 30) not in slots


def test_build_windows_creates_timezone_aware_windows():
    windows = build_windows(
        target_date=TARGET_DATE,
        timezone="Asia/Kolkata",
        ranges=WORKING_RANGES,
    )

    assert len(windows) == 1
    assert windows[0].start == local_time(9, 0)
    assert windows[0].end == local_time(12, 0)
    assert windows[0].start.tzinfo is not None


def test_time_window_rejects_naive_datetime():
    with pytest.raises(
        ValueError,
        match="timezone-aware",
    ):
        TimeWindow(
            start=datetime(2026, 12, 14, 9, 0),
            end=datetime(2026, 12, 14, 9, 30),
        )
