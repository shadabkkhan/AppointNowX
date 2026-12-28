
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    DoctorNotFoundError,
    NoAppointmentTypesConfiguredError,
    SlotDateInPastError,
    SlotDateTooFarError,
    UnknownAppointmentTypeError,
)

from app.models.appointment import Appointment, AppointmentStatus
from app.models.doctor import Doctor
from app.models.organization import Organization
from app.models.user import User
from app.services.availability_service import (
    get_effective_appointment_durations,
)
from app.services.slot_calculator import (
    TimeWindow,
    calculate_free_slots,
    day_block_reason,
)


WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)


def _as_utc(value: datetime) -> datetime:
    """MySQL naive datetimes represent UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


async def get_free_slots(
    session: AsyncSession,
    organization_id: int,
    doctor_id: int,
    target_date: date,
    appointment_type: str,
    now: datetime,
    lock_bookings: bool = False,
    exclude_appointment_id: int | None = None,
    duration_minutes_override: int | None = None,
) -> dict:
    result = await session.execute(
        select(
            Doctor,
            User.is_active,
            Organization.timezone,
            Organization.appointment_duration,
        )
        .join(User, User.id == Doctor.user_id)
        .join(
            Organization,
            Organization.id == Doctor.organization_id,
        )
        .where(
            Doctor.id == doctor_id,
            Doctor.organization_id == organization_id,
        )
    )

    row = result.one_or_none()

    if row is None:
        raise DoctorNotFoundError

    doctor, is_active, organization_timezone, organization_durations = row

    effective_timezone = doctor.timezone or organization_timezone

    try:
        doctor_timezone = ZoneInfo(effective_timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValueError("Invalid configured timezone.") from exc

    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware.")

    local_now = now.astimezone(doctor_timezone)
    days_ahead = (target_date - local_now.date()).days

    if days_ahead < 0:
        raise SlotDateInPastError

    if days_ahead > 60:
        raise SlotDateTooFarError

    durations = get_effective_appointment_durations(
        doctor,
        organization_durations,
    )

    if not durations:
        raise NoAppointmentTypesConfiguredError

    duration_minutes = durations.get(appointment_type)

    if duration_minutes is None:
        raise UnknownAppointmentTypeError(
            available_types=tuple(sorted(durations.keys()))
        )

    if duration_minutes_override is not None:
        if duration_minutes_override <= 0:
            raise ValueError("Duration override must be greater than zero.")

        duration_minutes = duration_minutes_override


    weekday = WEEKDAYS[target_date.weekday()]

    local_day_start = datetime.combine(
        target_date,
        time.min,
        tzinfo=doctor_timezone,
    )
    local_day_end = datetime.combine(
        target_date + timedelta(days=1),
        time.min,
        tzinfo=doctor_timezone,
    )

    day_start_utc = local_day_start.astimezone(timezone.utc)
    day_end_utc = local_day_end.astimezone(timezone.utc)

    booking_query = select(
        Appointment.scheduled_start,
        Appointment.scheduled_end,
    ).where(
        Appointment.doctor_id == doctor_id,
        Appointment.organization_id == organization_id,
        Appointment.status != AppointmentStatus.CANCELLED,
        Appointment.scheduled_start < day_end_utc,
        Appointment.scheduled_end > day_start_utc,
    )

    if exclude_appointment_id is not None:
        booking_query = booking_query.where(
            Appointment.id != exclude_appointment_id
        )


    if lock_bookings:
        booking_query = booking_query.with_for_update()

    booking_result = await session.execute(booking_query)

    bookings = [
        TimeWindow(
            start=_as_utc(start),
            end=_as_utc(end),
        )
        for start, end in booking_result.all()
    ]

    schedule = doctor.working_schedule or {}
    working_ranges = schedule.get(weekday, [])

    break_times = [
        item
        for item in (doctor.break_times or [])
        if weekday in item.get("days", [])
    ]

    leaves = doctor.leaves or []

    blocked_reason = day_block_reason(
        target_date=target_date,
        is_active=is_active,
        on_leave=doctor.on_leave,
        leaves=leaves,
        working_ranges=working_ranges,
        bookings_count=len(bookings),
        max_patient_per_day=doctor.max_patient_per_day,
    )

    slots = calculate_free_slots(
        target_date=target_date,
        timezone=effective_timezone,
        working_ranges=working_ranges,
        duration_minutes=duration_minutes,
        break_times=break_times,
        booked_windows=bookings,
        now=now,
        is_active=is_active,
        on_leave=doctor.on_leave,
        leaves=leaves,
        bookings_count=len(bookings),
        max_patient_per_day=doctor.max_patient_per_day,
    )

    return {
        "doctor_id": doctor.id,
        "date": target_date,
        "timezone": effective_timezone,
        "appointment_type": appointment_type,
        "duration_minutes": duration_minutes,
        "slots": slots,
        "blocked_reason": blocked_reason,
    }
