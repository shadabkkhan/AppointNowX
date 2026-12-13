
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    AppointmentNotFoundError,
    DoctorAccessDeniedError,
    DoctorNotFoundError,
    InvalidStatusTransitionError,
    SlotNotAvailableError,
)
from app.models.appointment import Appointment, AppointmentStatus
from app.models.doctor import Doctor
from app.models.organization import Organization
from app.models.user import User, UserRole
from app.schemas.appointments import AppointmentCreateReqst
from app.services.slot_service import get_free_slots


def _ensure_utc(value: datetime) -> datetime:
    """Treat naive MySQL datetimes as UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def assert_transition_allowed(
    current_status: AppointmentStatus,
    target_status: AppointmentStatus,
    scheduled_start: datetime,
    now: datetime,
) -> None:
    """Validate an appointment status transition without database access."""

    allowed_targets = {
        AppointmentStatus.PENDING: {
            AppointmentStatus.CONFIRMED,
            AppointmentStatus.CANCELLED,
        },
        AppointmentStatus.CONFIRMED: {
            AppointmentStatus.COMPLETED,
            AppointmentStatus.NO_SHOW,
            AppointmentStatus.CANCELLED,
        },
    }

    if target_status not in allowed_targets.get(current_status, set()):
        raise InvalidStatusTransitionError(
            f"Transition from '{current_status.value}' "
            f"to '{target_status.value}' is not allowed."
        )

    start_utc = _ensure_utc(scheduled_start)
    now_utc = _ensure_utc(now)

    if (
        target_status == AppointmentStatus.CANCELLED
        and now_utc >= start_utc
    ):
        raise InvalidStatusTransitionError(
            "Cannot cancel an appointment after its scheduled start time."
        )

    if (
        target_status in {
            AppointmentStatus.COMPLETED,
            AppointmentStatus.NO_SHOW,
        }
        and now_utc < start_utc
    ):
        raise InvalidStatusTransitionError(
            f"Cannot mark appointment as '{target_status.value}' "
            "before its scheduled start time."
        )


async def get_appointment(
    session: AsyncSession,
    organization_id: int,
    appointment_id: int,
    viewer: User,
) -> Appointment:
    """Get an appointment with organization and doctor ownership checks."""

    result = await session.execute(
        select(Appointment).where(
            Appointment.id == appointment_id,
            Appointment.organization_id == organization_id,
        )
    )

    appointment = result.scalar_one_or_none()

    if appointment is None:
        raise AppointmentNotFoundError

    if viewer.role == UserRole.DOCTOR:
        doctor_id = await session.scalar(
            select(Doctor.id).where(
                Doctor.user_id == viewer.id,
                Doctor.organization_id == organization_id,
            )
        )

        if doctor_id is None or appointment.doctor_id != doctor_id:
            raise DoctorAccessDeniedError

    return appointment


async def cancel_appointment(
    session: AsyncSession,
    organization_id: int,
    appointment_id: int,
    reason: str | None,
    now: datetime,
) -> Appointment:
    """Cancel an appointment and save its cancellation reason."""

    try:
        result = await session.execute(
            select(Appointment)
            .where(
                Appointment.id == appointment_id,
                Appointment.organization_id == organization_id,
            )
            .with_for_update()
        )

        appointment = result.scalar_one_or_none()

        if appointment is None:
            raise AppointmentNotFoundError

        assert_transition_allowed(
            current_status=appointment.status,
            target_status=AppointmentStatus.CANCELLED,
            scheduled_start=appointment.scheduled_start,
            now=now,
        )

        appointment.status = AppointmentStatus.CANCELLED
        appointment.cancellation_reason = reason

        await session.commit()
        await session.refresh(appointment)

        return appointment

    except Exception:
        await session.rollback()
        raise


async def change_status(
    session: AsyncSession,
    organization_id: int,
    appointment_id: int,
    target_status: AppointmentStatus,
    now: datetime,
) -> Appointment:
    """Change an appointment status without allowing cancellation here."""

    try:
        if target_status == AppointmentStatus.CANCELLED:
            raise InvalidStatusTransitionError(
                "Cancellation must be performed through the cancellation endpoint."
            )

        result = await session.execute(
            select(Appointment)
            .where(
                Appointment.id == appointment_id,
                Appointment.organization_id == organization_id,
            )
            .with_for_update()
        )

        appointment = result.scalar_one_or_none()

        if appointment is None:
            raise AppointmentNotFoundError

        assert_transition_allowed(
            current_status=appointment.status,
            target_status=target_status,
            scheduled_start=appointment.scheduled_start,
            now=now,
        )

        appointment.status = target_status

        await session.commit()
        await session.refresh(appointment)

        return appointment

    except Exception:
        await session.rollback()
        raise


async def create_appointment(
    session: AsyncSession,
    organization_id: int,
    data: AppointmentCreateReqst,
    now: datetime,
) -> Appointment:
    try:
        # 1. Lock the doctor row within the current organization.
        doctor_result = await session.execute(
            select(Doctor)
            .where(
                Doctor.id == data.doctor_id,
                Doctor.organization_id == organization_id,
            )
            .with_for_update()
        )

        doctor = doctor_result.scalar_one_or_none()

        if doctor is None:
            raise DoctorNotFoundError

        # 2. Resolve the effective timezone.
        organization_timezone = await session.scalar(
            select(Organization.timezone).where(
                Organization.id == organization_id
            )
        )

        if organization_timezone is None:
            raise ValueError("Organization timezone is not configured.")

        effective_timezone = doctor.timezone or organization_timezone
        doctor_timezone = ZoneInfo(effective_timezone)
        requested_start = data.start.astimezone(doctor_timezone)

        # 3. Recalculate availability using a locking read for bookings.
        availability = await get_free_slots(
            session=session,
            organization_id=organization_id,
            doctor_id=doctor.id,
            target_date=requested_start.date(),
            appointment_type=data.appointment_type,
            now=now,
            lock_bookings=True,
        )

        if availability["timezone"] != effective_timezone:
            raise ValueError("Doctor timezone changed during booking.")

        # 4. Verify the requested instant is still available.
        if not any(
            requested_start == available_slot
            for available_slot in availability["slots"]
        ):
            raise SlotNotAvailableError

        # 5. Calculate the appointment end and convert to UTC.
        start_utc = requested_start.astimezone(timezone.utc)

        end_utc = start_utc + timedelta(
            minutes=availability["duration_minutes"]
        )

        # 6. Create the confirmed appointment.
        appointment = Appointment(
            organization_id=organization_id,
            doctor_id=doctor.id,
            patient_name=data.patient.name,
            patient_phone=data.patient.phone,
            patient_email=(
                str(data.patient.email)
                if data.patient.email is not None
                else None
            ),
            patient_age=data.patient.age,
            appointment_type=data.appointment_type,
            scheduled_start=start_utc,
            scheduled_end=end_utc,
            timezone=effective_timezone,
            status=AppointmentStatus.CONFIRMED,
            amount=(
                doctor.amount
                if doctor.amount is not None
                else Decimal("0.00")
            ),
            currency=doctor.currency,
            notes=data.notes,
        )

        session.add(appointment)

        # 7. Commit once after successful validation and insertion.
        await session.commit()
        await session.refresh(appointment)

        return appointment

    except Exception:
        await session.rollback()
        raise
