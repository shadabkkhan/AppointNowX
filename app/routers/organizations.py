
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_roles
from app.core.exceptions import (
    OrganizationNotFoundError,
    PhoneNumberInUseError,
)
from app.db.session import get_db
from app.models.user import User, UserRole
from app.schemas.organizations import (
    OrganizationResponse,
    OrganizationUpdateReqst,
)
from app.services.organization_service import (
    get_organization,
    update_organization,
)
from app.schemas.appointment_durations import AppointmentDurationsReqst
from app.services.organization_service import update_organization_appointment_durations

router = APIRouter(
    prefix="/organizations",
    tags=["Organizations"],
)


@router.get(
    "/me",
    response_model=OrganizationResponse,
)


async def read_my_organization(
    current_user: User = Depends(
        require_roles(
            UserRole.OWNER,
            UserRole.ADMIN,
            UserRole.DOCTOR,
        )
    ),
    session: AsyncSession = Depends(get_db),
) -> OrganizationResponse:
    try:
        organization = await get_organization(session, current_user)
    except OrganizationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found.",
        ) from exc

    return OrganizationResponse.model_validate(organization)


@router.patch(
    "/me",
    response_model=OrganizationResponse,
)
async def update_my_organization(
    data: OrganizationUpdateReqst,
    current_user: User = Depends(
        require_roles(UserRole.OWNER)
    ),
    session: AsyncSession = Depends(get_db),
) -> OrganizationResponse:
    try:
        organization = await update_organization(
            session=session,
            current_user=current_user,
            data=data,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found.",
        ) from exc
    except PhoneNumberInUseError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Phone number is already in use.",
        ) from exc

    return OrganizationResponse.model_validate(organization)


@router.put(
    "/me/appointment-durations",
    response_model=OrganizationResponse,
)
async def update_my_organization_appointment_durations(
    data: AppointmentDurationsReqst,
    current_user: User = Depends(
        require_roles(UserRole.OWNER)
    ),
    session: AsyncSession = Depends(get_db),
) -> OrganizationResponse:
    try:
        organization = await update_organization_appointment_durations(
            session=session,
            current_user=current_user,
            appointment_duration=data.appointment_duration,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found.",
        ) from exc

    return OrganizationResponse.model_validate(organization)