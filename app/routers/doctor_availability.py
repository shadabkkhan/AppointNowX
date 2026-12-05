
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_roles
from app.core.exceptions import (
    DoctorAccessDeniedError,
    DoctorNotFoundError,
)
from app.db.session import get_db
from app.models.user import User, UserRole
from app.schemas.availability import (
    AvailabilityResponse,
    AvailabilitySettingsUpdateReqst,
    WeeklyScheduleReqst,
    BreakTimesUpdateReqst,
    LeavesUpdateReqst,
)
from app.services.availability_service import (
    get_doctor_availability,
    set_working_schedule,
    update_availability_settings,
    set_break_times,
    set_leaves,
)


router = APIRouter(
    prefix="/doctors",
    tags=["Doctor Availability"],
)


def handle_doctor_access_error(exc: Exception) -> HTTPException:
    if isinstance(exc, DoctorNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Doctor not found.",
        )

    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="You do not have permission to access this doctor.",
    )


@router.get(
    "/{doctor_id}/availability",
    response_model=AvailabilityResponse,
)
async def read_doctor_availability(
    doctor_id: int,
    current_user: User = Depends(
        require_roles(
            UserRole.OWNER,
            UserRole.ADMIN,
            UserRole.DOCTOR,
        )
    ),
    session: AsyncSession = Depends(get_db),
) -> AvailabilityResponse:
    try:
        return await get_doctor_availability(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
        )
    except (DoctorNotFoundError, DoctorAccessDeniedError) as exc:
        raise handle_doctor_access_error(exc) from exc


@router.put(
    "/{doctor_id}/working-schedule",
    response_model=AvailabilityResponse,
)
async def update_doctor_working_schedule(
    doctor_id: int,
    data: WeeklyScheduleReqst,
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
    session: AsyncSession = Depends(get_db),
) -> AvailabilityResponse:
    try:
        return await set_working_schedule(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
            data=data,
        )
    except DoctorNotFoundError as exc:
        raise handle_doctor_access_error(exc) from exc


@router.patch(
    "/{doctor_id}/availability-settings",
    response_model=AvailabilityResponse,
)
async def update_doctor_availability_settings(
    doctor_id: int,
    data: AvailabilitySettingsUpdateReqst,
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
    session: AsyncSession = Depends(get_db),
) -> AvailabilityResponse:
    try:
        return await update_availability_settings(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
            data=data,
        )
    except DoctorNotFoundError as exc:
        raise handle_doctor_access_error(exc) from exc



@router.put(
    "/{doctor_id}/break-times",
    response_model=AvailabilityResponse,
)
async def update_doctor_break_times(
    doctor_id: int,
    data: BreakTimesUpdateReqst,
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
    session: AsyncSession = Depends(get_db),
) -> AvailabilityResponse:
    try:
        return await set_break_times(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
            payload=data,
        )
    except (DoctorNotFoundError, DoctorAccessDeniedError) as exc:
        raise handle_doctor_access_error(exc) from exc


@router.put(
    "/{doctor_id}/leaves",
    response_model=AvailabilityResponse,
)
async def update_doctor_leaves(
    doctor_id: int,
    data: LeavesUpdateReqst,
    current_user: User = Depends(
        require_roles(UserRole.OWNER, UserRole.ADMIN)
    ),
    session: AsyncSession = Depends(get_db),
) -> AvailabilityResponse:
    try:
        return await set_leaves(
            session=session,
            current_user=current_user,
            doctor_id=doctor_id,
            payload=data,
        )
    except (DoctorNotFoundError, DoctorAccessDeniedError) as exc:
        raise handle_doctor_access_error(exc) from exc
