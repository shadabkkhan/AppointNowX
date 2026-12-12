
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    DoctorNotFoundError,
    SlotNotAvailableError,
)
from app.models.appointment import Appointment, AppointmentStatus
from app.models.doctor import Doctor
from app.schemas.appointments import AppointmentCreateReqst
from app.services.slot_service import get_free_slots
from app.models.organization import Organization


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

        # 2. Convert the requested instant to the doctor's timezone.
        # The organization's timezone is used when the doctor has no override.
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

        # Use the effective timezone returned by the availability service.
        if availability["timezone"] != effective_timezone:
            raise ValueError("Doctor timezone changed during booking.")

        # 4. Verify that the requested instant is still available.
        if not any(
            requested_start == available_slot
            for available_slot in availability["slots"]
        ):
            raise SlotNotAvailableError

        # 5. Calculate the appointment end and convert both boundaries to UTC.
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
