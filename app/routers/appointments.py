
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_roles
from app.core.exceptions import (
    DoctorNotFoundError,
    InvalidSlotDateError,
    NoAppointmentTypesConfiguredError,
    SlotNotAvailableError,
    UnknownAppointmentTypeError,
)
from app.core.time import get_now
from app.db.session import get_db
from app.models.user import User, UserRole
from app.schemas.appointments import (
    AppointmentCreateReqst,
    AppointmentResponse,
)
from app.services.appointment_service import create_appointment


router = APIRouter(
    prefix="/appointments",
    tags=["Appointments"],
)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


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
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Unknown appointment type.",
        ) from exc

    except InvalidSlotDateError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Appointment date must be within the next 60 days.",
        ) from exc

    except NoAppointmentTypesConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No appointment types are configured for this doctor.",
        ) from exc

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
    )
