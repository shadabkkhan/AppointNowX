
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo


SLOT_STEP_MINUTES = 15
MIN_BOOKING_LEAD_MINUTES = 30

DayBlockReason = Literal[
    "inactive",
    "on_leave",
    "leave",
    "not_working",
    "daily_limit",
]


@dataclass(frozen=True)
class TimeWindow:
    """A half-open time interval [start, end)."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.start.utcoffset() is None:
            raise ValueError("Window start must be timezone-aware.")

        if self.end.tzinfo is None or self.end.utcoffset() is None:
            raise ValueError("Window end must be timezone-aware.")

        if self.end <= self.start:
            raise ValueError("Window end must be later than start.")


def overlaps(first: TimeWindow, second: TimeWindow) -> bool:
    """Return whether two half-open intervals overlap."""

    return first.start < second.end and second.start < first.end


def _parse_date(value: date | str) -> date:
    if isinstance(value, datetime):
        raise ValueError("Expected a date, not a datetime.")

    if isinstance(value, date):
        return value

    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("Date must use YYYY-MM-DD format.") from exc

    raise TypeError("Date must be a date object or ISO date string.")


def _get_weekday(target_date: date) -> str:
    return (
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    )[target_date.weekday()]


def day_block_reason(
    target_date: date,
    is_active: bool,
    on_leave: bool,
    leaves: Sequence[Mapping[str, object]] | None,
    working_ranges: Sequence[Mapping[str, str]],
    bookings_count: int,
    max_patient_per_day: int | None,
) -> DayBlockReason | None:
    """
    Determine whether a doctor can accept appointments on a date.

    Blocker precedence:
    inactive -> on_leave -> leave -> not_working -> daily_limit.
    """

    if is_active is False:
        return "inactive"

    if on_leave is True:
        return "on_leave"

    for leave in leaves or ():
        start_date = _parse_date(leave["start_date"])
        end_date = _parse_date(leave["end_date"])

        if start_date <= target_date <= end_date:
            return "leave"

    if not working_ranges:
        return "not_working"

    if (
        max_patient_per_day is not None
        and bookings_count >= max_patient_per_day
    ):
        return "daily_limit"

    return None


def build_windows(
    target_date: date,
    timezone: str,
    ranges: Sequence[Mapping[str, str]],
) -> list[TimeWindow]:
    """
    Convert HH:MM working ranges into timezone-aware datetime windows.
    """

    zone = ZoneInfo(timezone)
    windows: list[TimeWindow] = []

    for item in ranges:
        try:
            start_time = time.fromisoformat(item["start"])
            end_time = time.fromisoformat(item["end"])
        except (KeyError, ValueError) as exc:
            raise ValueError(
                "Working ranges must contain valid start and end HH:MM values."
            ) from exc

        start = datetime.combine(target_date, start_time, tzinfo=zone)
        end = datetime.combine(target_date, end_time, tzinfo=zone)

        windows.append(TimeWindow(start=start, end=end))

    return sorted(windows, key=lambda window: window.start)


def _build_break_windows(
    target_date: date,
    timezone: str,
    break_times: Sequence[Mapping[str, object]],
) -> list[TimeWindow]:
    """Build only the breaks that apply to the target weekday."""

    weekday = _get_weekday(target_date)
    applicable_breaks: list[dict[str, str]] = []

    for item in break_times:
        days = item.get("days", [])

        if not isinstance(days, (list, tuple)):
            raise ValueError("Break days must be a list of weekdays.")

        if weekday in days:
            applicable_breaks.append(
                {
                    "start": str(item["start"]),
                    "end": str(item["end"]),
                }
            )

    return build_windows(target_date, timezone, applicable_breaks)


def _normalize_window(
    window: TimeWindow,
    timezone: ZoneInfo,
) -> TimeWindow:
    """Convert a window into the doctor's effective timezone."""

    return TimeWindow(
        start=window.start.astimezone(timezone),
        end=window.end.astimezone(timezone),
    )


def calculate_free_slots(
    target_date: date,
    timezone: str,
    working_ranges: Sequence[Mapping[str, str]],
    duration_minutes: int,
    break_times: Sequence[Mapping[str, object]] | None,
    booked_windows: Sequence[TimeWindow] | None,
    now: datetime,
    is_active: bool = True,
    on_leave: bool = False,
    leaves: Sequence[Mapping[str, object]] | None = None,
    bookings_count: int = 0,
    max_patient_per_day: int | None = None,
) -> list[datetime]:
    """
    Calculate available appointment start times.

    Candidate starts are generated every 15 minutes from the beginning
    of each working range.

    All returned datetimes use the doctor's effective timezone.
    """

    if duration_minutes <= 0:
        raise ValueError("Appointment duration must be greater than zero.")

    if bookings_count < 0:
        raise ValueError("Bookings count cannot be negative.")

    if max_patient_per_day is not None and max_patient_per_day <= 0:
        raise ValueError("Daily patient limit must be greater than zero.")

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Now must be timezone-aware.")

    zone = ZoneInfo(timezone)
    local_now = now.astimezone(zone)

    reason = day_block_reason(
        target_date=target_date,
        is_active=is_active,
        on_leave=on_leave,
        leaves=leaves,
        working_ranges=working_ranges,
        bookings_count=bookings_count,
        max_patient_per_day=max_patient_per_day,
    )

    if reason is not None:
        return []

    work_windows = build_windows(
        target_date=target_date,
        timezone=timezone,
        ranges=working_ranges,
    )

    break_windows = _build_break_windows(
        target_date=target_date,
        timezone=timezone,
        break_times=break_times or (),
    )

    normalized_bookings = [
        _normalize_window(window, zone)
        for window in (booked_windows or ())
    ]

    blocked_windows = break_windows + normalized_bookings

    minimum_start = local_now + timedelta(
        minutes=MIN_BOOKING_LEAD_MINUTES
    )

    duration = timedelta(minutes=duration_minutes)
    step = timedelta(minutes=SLOT_STEP_MINUTES)

    available_slots: list[datetime] = []

    for work_window in work_windows:
        candidate_start = work_window.start

        while candidate_start + duration <= work_window.end:
            candidate_end = candidate_start + duration

            candidate = TimeWindow(
                start=candidate_start,
                end=candidate_end,
            )

            if candidate_start >= minimum_start:
                has_conflict = any(
                    overlaps(candidate, blocked)
                    for blocked in blocked_windows
                )

                if not has_conflict:
                    available_slots.append(candidate_start)

            candidate_start += step

    return sorted(available_slots)
