from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_roles
from app.core.exceptions import (
    DoctorAccessDeniedError,
    DoctorNotFoundError,
    EmailAlreadyRegisteredError,
)
from app.db.session import get_db
from app.models.user import User, UserRole
from app.schemas.doctors import (
    DoctorCreateReqst,
    DoctorResponse,
    DoctorUpdateReqst,
    DoctorListFilters,
    DoctorListItem,
    DoctorListResponse,
)
from app.services.doctor_service import (
    create_doctor,
    get_doctor,
    set_doctor_active,
    update_doctor,
    list_doctors as list_doctors_service,
    update_doctor_appointment_durations,
)
from app.schemas.appointment_durations import (
    DoctorAppointmentDurationsReqst,
)

from datetime import date, datetime

from app.core.time import get_now
from app.core.exceptions import (
    InvalidSlotDateError,
    NoAppointmentTypesConfiguredError,
    UnknownAppointmentTypeError,
)
from app.schemas.slots import DoctorSlotsResponse
from app.services.slot_service import get_free_slots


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


@router.get("", response_model=DoctorListResponse)
async def get_doctors(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    name: str | None = Query(default=None, max_length=100),
    speciality: str | None = Query(default=None, max_length=100),
    is_active: bool | None = Query(default=None),
    walk_in: bool | None = Query(default=None),
    on_leave: bool | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
) -> DoctorListResponse:

    filters = DoctorListFilters(
        name=name,
        speciality=speciality,
        is_active=is_active,
        walk_in=walk_in,
        on_leave=on_leave,
    )

    rows, total = await list_doctors_service(
        session=session,
        current_user=current_user,
        filters=filters,
        limit=limit,
        offset=offset,
    )

    items = [
        DoctorListItem(
            id=doctor.id,
            name=doctor.name,
            speciality=doctor.speciality,
            email=user.email,
            is_active=user.is_active,
            on_leave=doctor.on_leave,
            walk_in=doctor.walk_in,
            years_of_experience=doctor.years_of_experience,
        )
        for doctor, user in rows
    ]

    return DoctorListResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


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


@router.post(
    "/{doctor_id}/deactivate",
    response_model=DoctorResponse,
)
async def deactivate_doctor(
    doctor_id: int,
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
    session: AsyncSession = Depends(get_db),
) -> DoctorResponse:
    try:
        doctor = await set_doctor_active(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
            is_active=False,
        )
    except DoctorNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Doctor not found.",
        ) from exc

    return DoctorResponse.model_validate(doctor)


@router.post(
    "/{doctor_id}/reactivate",
    response_model=DoctorResponse,
)
async def reactivate_doctor(
    doctor_id: int,
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
    session: AsyncSession = Depends(get_db),
) -> DoctorResponse:
    try:
        doctor = await set_doctor_active(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
            is_active=True,
        )
    except DoctorNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Doctor not found.",
        ) from exc

    return DoctorResponse.model_validate(doctor)


@router.patch(
        "/{doctor_id}",
        response_model=DoctorResponse,
)
async def update_doctor_profile(
        doctor_id: int,
        data: DoctorUpdateReqst,
        current_user: User = Depends(
            require_roles(UserRole.OWNER, UserRole.ADMIN)
        ),
        session: AsyncSession = Depends(get_db),
) -> DoctorResponse:
    try:
        doctor = await update_doctor(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
            data=data,
        )

    except DoctorNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Doctor not found",
        ) from exc

    return DoctorResponse.model_validate(doctor)


@router.put(
    "/{doctor_id}/appointment-durations",
    response_model=DoctorResponse,
)
async def update_doctor_durations(
    doctor_id: int,
    data: DoctorAppointmentDurationsReqst,
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
    session: AsyncSession = Depends(get_db),
) -> DoctorResponse:
    try:
        doctor = await update_doctor_appointment_durations(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
            appointment_duration=data.appointment_duration,
        )
    except DoctorNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Doctor not found.",
        ) from exc

    return DoctorResponse.model_validate(doctor)



@router.get(
    "/{doctor_id}/slots",
    response_model=DoctorSlotsResponse,
)
async def read_doctor_slots(
    doctor_id: int,
    target_date: date = Query(alias="date"),
    appointment_type: str = Query(min_length=2, max_length=30),
    now: datetime = Depends(get_now),
    current_user: User = Depends(
        require_roles(
            UserRole.OWNER,
            UserRole.ADMIN,
            UserRole.DOCTOR,
        )
    ),
    session: AsyncSession = Depends(get_db),
) -> DoctorSlotsResponse:
    try:
        await get_doctor(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
        )

        result = await get_free_slots(
            session=session,
            organization_id=current_user.organization_id,
            doctor_id=doctor_id,
            target_date=target_date,
            appointment_type=appointment_type,
            now=now,
        )

    except DoctorNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Doctor not found.",
        ) from exc

    except DoctorAccessDeniedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this doctor.",
        ) from exc

    except (
        InvalidSlotDateError,
        UnknownAppointmentTypeError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid date or appointment type.",
        ) from exc

    except NoAppointmentTypesConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No appointment types are configured.",
        ) from exc

    return DoctorSlotsResponse(**result)
