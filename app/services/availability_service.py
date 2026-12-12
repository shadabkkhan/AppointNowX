
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.doctor import Doctor
from app.models.organization import Organization
from app.models.user import User
from app.schemas.availability import (
    AvailabilityResponse,
    AvailabilitySettingsUpdateReqst,
    WEEKDAYS,
    WeeklyScheduleReqst,
    BreakTimesUpdateReqst,
    LeavesUpdateReqst,
)
from app.services.doctor_service import get_doctor


def get_effective_appointment_durations(
    doctor: Doctor,
    organization_durations: dict[str, int] | None,
) -> dict[str, int]:
    if doctor.appointment_duration:
        return dict(doctor.appointment_duration)

    if organization_durations:
        return dict(organization_durations)

    return {}


async def get_doctor_availability(
    session: AsyncSession,
    current_user: User,
    doctor_id: int,
) -> AvailabilityResponse:
    doctor = await get_doctor(
        session=session,
        current_user=current_user,
        doctor_id=doctor_id,
    )

    organization_result = await session.execute(
        select(
            Organization.timezone,
            Organization.appointment_duration,
        ).where(
            Organization.id == doctor.organization_id
        )
    )

    organization_timezone, organization_appointment_duration = (
        organization_result.one()
    )

    effective_timezone = doctor.timezone or organization_timezone

    working_schedule = {
        day: (doctor.working_schedule or {}).get(day, [])
        for day in WEEKDAYS
    }

    return AvailabilityResponse(
        doctor_id=doctor.id,
        effective_timezone=effective_timezone,
        appointment_duration=get_effective_appointment_durations(
            doctor,
            organization_appointment_duration,
        ),
        working_schedule=WeeklyScheduleReqst.model_validate(
            working_schedule
        ),
        break_times=doctor.break_times or [],
        leaves=doctor.leaves or [],
        on_leave=doctor.on_leave,
        max_patient_per_day=doctor.max_patient_per_day,
        walk_in=doctor.walk_in,
    )


async def set_working_schedule(
    session: AsyncSession,
    current_user: User,
    doctor_id: int,
    data: WeeklyScheduleReqst,
) -> AvailabilityResponse:
    doctor = await get_doctor(
        session=session,
        current_user=current_user,
        doctor_id=doctor_id,
    )

    doctor.working_schedule = data.model_dump(mode="json")

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    return await get_doctor_availability(
        session=session,
        current_user=current_user,
        doctor_id=doctor_id,
    )


async def update_availability_settings(
    session: AsyncSession,
    current_user: User,
    doctor_id: int,
    data: AvailabilitySettingsUpdateReqst,
) -> AvailabilityResponse:
    doctor = await get_doctor(
        session=session,
        current_user=current_user,
        doctor_id=doctor_id,
    )

    update_data = data.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        setattr(doctor, field, value)

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    return await get_doctor_availability(
        session=session,
        current_user=current_user,
        doctor_id=doctor_id,
    )


async def set_break_times(
    session: AsyncSession,
    current_user: User,
    doctor_id: int,
    payload: BreakTimesUpdateReqst,
) -> Doctor:
    doctor = await get_doctor(
        session=session,
        current_user=current_user,
        doctor_id=doctor_id,
    )

    doctor.break_times = [
        item.model_dump(mode="json")
        for item in payload.break_times
    ]

    try:
        await session.commit()
        await session.refresh(doctor)
    except Exception:
        await session.rollback()
        raise

    return await get_doctor_availability(
        session=session,
        current_user=current_user,
        doctor_id=doctor_id,
    )


async def set_leaves(
    session: AsyncSession,
    current_user: User,
    doctor_id: int,
    payload: LeavesUpdateReqst,
) -> Doctor:
    doctor = await get_doctor(
        session=session,
        current_user=current_user,
        doctor_id=doctor_id,
    )

    doctor.leaves = [
        item.model_dump(mode="json")
        for item in payload.leaves
    ]

    try:
        await session.commit()
        await session.refresh(doctor)
    except Exception:
        await session.rollback()
        raise

    return await get_doctor_availability(
        session=session,
        current_user=current_user,
        doctor_id=doctor_id,
    )