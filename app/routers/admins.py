
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.exceptions import (
    AdminNotFoundError,
    AdminSelfModificationError,
    EmailAlreadyRegisteredError,
)
from app.db.session import get_db
from app.models.user import User, UserRole
from app.schemas.admins import AdminCreateReqst, AdminResponse
from app.services.admin_service import (
    create_admin,
    deactivate_admin,
    list_admins,
    reactivate_admin,
)


router = APIRouter(
    prefix="/admins",
    tags=["Admin Management"],
)


def require_owner(current_user: User) -> None:
    if current_user.role != UserRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only organization owners can manage admins.",
        )


@router.post(
    "",
    response_model=AdminResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_organization_admin(
    data: AdminCreateReqst,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> User:
    require_owner(current_user)

    try:
        return await create_admin(
            session=session,
            current_user=current_user,
            data=data,
        )
    except EmailAlreadyRegisteredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from exc


@router.get(
    "",
    response_model=list[AdminResponse],
)
async def get_organization_admins(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> list[User]:
    require_owner(current_user)

    return await list_admins(
        session=session,
        current_user=current_user,
    )


@router.post(
    "/{admin_id}/deactivate",
    response_model=AdminResponse,
)
async def deactivate_organization_admin(
    admin_id: int,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> User:
    require_owner(current_user)

    try:
        return await deactivate_admin(
            session=session,
            current_user=current_user,
            admin_id=admin_id,
        )
    except AdminSelfModificationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot modify your own account.",
        ) from exc
    except AdminNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Admin not found.",
        ) from exc


@router.post(
    "/{admin_id}/reactivate",
    response_model=AdminResponse,
)
async def reactivate_organization_admin(
    admin_id: int,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> User:
    require_owner(current_user)

    try:
        return await reactivate_admin(
            session=session,
            current_user=current_user,
            admin_id=admin_id,
        )
    except AdminSelfModificationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot modify your own account.",
        ) from exc
    except AdminNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Admin not found.",
        ) from exc
