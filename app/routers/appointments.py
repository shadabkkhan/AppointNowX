
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_roles
from app.core.exceptions import (
    AppointmentNotFoundError,
    DoctorAccessDeniedError,
    DoctorNotFoundError,
    InvalidSlotDateError,
    InvalidStatusTransitionError,
    NoAppointmentTypesConfiguredError,
    SlotNotAvailableError,
    UnknownAppointmentTypeError,
)
from app.core.time import get_now
from app.db.session import get_db
from app.models.appointment import AppointmentStatus
from app.models.user import User, UserRole
from app.schemas.appointments import (
    AppointmentCancelReqst,
    AppointmentCreateReqst,
    AppointmentResponse,
    AppointmentStatusUpdateReqst,
    AppointmentRescheduleReqst,
)
from app.services.appointment_service import (
    cancel_appointment,
    change_status,
    create_appointment,
    get_appointment,
    reschedule_appointment,
)


router = APIRouter(
    prefix="/appointments",
    tags=["Appointments"],
)


def _as_utc(value: datetime) -> datetime:
    """Treat naive MySQL datetimes as UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def _appointment_response(
    appointment,
) -> AppointmentResponse:
    return AppointmentResponse(
        id=appointment.id,
        doctor_id=appointment.doctor_id,
        appointment_type=appointment.appointment_type,
        start=_as_utc(appointment.scheduled_start),
        end=_as_utc(appointment.scheduled_end),
        status=appointment.status,
        amount=appointment.amount,
        currency=appointment.currency,
        patient_name=appointment.patient_name,
        patient_phone=appointment.patient_phone,
        cancellation_reason=appointment.cancellation_reason,
    )


@router.post(
    "",
    response_model=AppointmentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_appointment_endpoint(
    data: AppointmentCreateReqst,
    now: datetime = Depends(get_now),
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
    session: AsyncSession = Depends(get_db),
) -> AppointmentResponse:
    try:
        appointment = await create_appointment(
            session=session,
            organization_id=current_user.organization_id,
            data=data,
            now=now,
        )

    except DoctorNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Doctor not found.",
        ) from exc

    except SlotNotAvailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The requested appointment slot is no longer available.",
        ) from exc

    except UnknownAppointmentTypeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unknown appointment type.",
        ) from exc

    except InvalidSlotDateError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Appointment date must be within the next 60 days.",
        ) from exc

    except NoAppointmentTypesConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No appointment types are configured for this doctor.",
        ) from exc

    return _appointment_response(appointment)


@router.get(
    "/{appointment_id}",
    response_model=AppointmentResponse,
)
async def get_appointment_endpoint(
    appointment_id: int,
    current_user: User = Depends(
        require_roles(
            UserRole.OWNER,
            UserRole.ADMIN,
            UserRole.DOCTOR,
        )
    ),
    session: AsyncSession = Depends(get_db),
) -> AppointmentResponse:
    try:
        appointment = await get_appointment(
            session=session,
            organization_id=current_user.organization_id,
            appointment_id=appointment_id,
            viewer=current_user,
        )

    except AppointmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Appointment not found.",
        ) from exc

    except DoctorAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot access another doctor's appointment.",
        ) from exc

    return _appointment_response(appointment)


@router.post(
    "/{appointment_id}/cancel",
    response_model=AppointmentResponse,
)
async def cancel_appointment_endpoint(
    appointment_id: int,
    data: AppointmentCancelReqst | None = None,
    now: datetime = Depends(get_now),
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
    session: AsyncSession = Depends(get_db),
) -> AppointmentResponse:
    try:
        appointment = await cancel_appointment(
            session=session,
            organization_id=current_user.organization_id,
            appointment_id=appointment_id,
            reason=data.reason if data else None,
            now=now,
        )

    except AppointmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Appointment not found.",
        ) from exc

    except InvalidStatusTransitionError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    return _appointment_response(appointment)


@router.post(
    "/{appointment_id}/status",
    response_model=AppointmentResponse,
)
async def change_appointment_status_endpoint(
    appointment_id: int,
    data: AppointmentStatusUpdateReqst,
    now: datetime = Depends(get_now),
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
    session: AsyncSession = Depends(get_db),
) -> AppointmentResponse:
    try:
        target_status = AppointmentStatus(data.status)

        appointment = await change_status(
            session=session,
            organization_id=current_user.organization_id,
            appointment_id=appointment_id,
            target_status=target_status,
            now=now,
        )

    except AppointmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Appointment not found.",
        ) from exc

    except InvalidStatusTransitionError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    return _appointment_response(appointment)


@router.post(
    "/{appointment_id}/reschedule",
    response_model=AppointmentResponse,
)
async def reschedule_appointment_endpoint(
    appointment_id: int,
    data: AppointmentRescheduleReqst,
    now: datetime = Depends(get_now),
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
    session: AsyncSession = Depends(get_db),
) -> AppointmentResponse:
    try:
        appointment = await reschedule_appointment(
            session=session,
            organization_id=current_user.organization_id,
            appointment_id=appointment_id,
            new_start=data.new_start,
            now=now,
        )

    except AppointmentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Appointment not found.",
        ) from exc

    except (
        InvalidStatusTransitionError,
        SlotNotAvailableError,
        InvalidSlotDateError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    except NoAppointmentTypesConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No appointment types are configured for this doctor.",
        ) from exc

    except UnknownAppointmentTypeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unknown appointment type.",
        ) from exc

    return _appointment_response(appointment)