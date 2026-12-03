from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_roles
from app.core.exceptions import (
    DoctorAccessDeniedError,
    DoctorNotFoundError,
    EmailAlreadyRegisteredError,
)
from app.db.session import get_db
from app.models.user import User, UserRole
from app.schemas.doctors import DoctorCreateReqst, DoctorResponse
from app.services.doctor_service import create_doctor, get_doctor


router = APIRouter(
    prefix="/doctors",
    tags=["Doctors"],
)


@router.post(
    "",
    response_model=DoctorResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_doctor_profile(
    data: DoctorCreateReqst,
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
    session: AsyncSession = Depends(get_db),
) -> DoctorResponse:

    try:
        doctor = await create_doctor(
            session=session,
            current_user=current_user,
            data=data,
        )

    except EmailAlreadyRegisteredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from exc

    
    doctor = await get_doctor(
        session=session,
        current_user=current_user,
        doctor_id=doctor.id,
    )

    return DoctorResponse.model_validate(doctor)


@router.get(
    "/{doctor_id}",
    response_model=DoctorResponse,
)
async def read_doctor_profile(
    doctor_id: int,
    current_user: User = Depends(
        require_roles(
            UserRole.OWNER,
            UserRole.ADMIN,
            UserRole.DOCTOR,
        )
    ),
    session: AsyncSession = Depends(get_db),
) -> DoctorResponse:

    try:
        doctor = await get_doctor(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
        )

    except DoctorNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Doctor not found.",
        ) from exc

    except DoctorAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this doctor profile.",
        ) from exc

    return DoctorResponse.model_validate(doctor)