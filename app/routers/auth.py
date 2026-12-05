from app.core.config import settings

from fastapi import APIRouter, Depends, HTTPException, status, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    AccountDisabledError,
    EmailAlreadyRegisteredError,
    InvalidCredentialsError,
)
from app.db.session import get_db
from app.schemas.registration import (
    OrganizationRegistrationReqst,
    RegistrationResponse,
)
from app.services.registration_service import register_organization

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.auth import (
    CurrentUserResponse,
    LoginRequest,
    TokenResponse,
    ChangePasswordReqst
    )

from app.services.auth_service import authenticate_user, change_password
from app.core.tokens import create_access_token

from app.core.exceptions import (
    InvalidCurrentPasswordError,
    PasswordUnchangedError,
)


router = APIRouter(
    prefix="/auth",
    tags=["Authentication"],
)

@router.get(
    "/me",
    response_model=CurrentUserResponse,
)
async def get_me(
    current_user: User = Depends(get_current_user),
) -> User:
    return current_user


@router.post(
    "/register",
    response_model=RegistrationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    data: OrganizationRegistrationReqst,
    session: AsyncSession = Depends(get_db),
) -> RegistrationResponse:

    try:
        organization, owner = await register_organization(
            session=session,
            data=data,
        )

    except EmailAlreadyRegisteredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from exc

    return RegistrationResponse(
        organization=organization,
        owner=owner,
    )


@router.post(
    "/login",
    response_model=TokenResponse,
)
async def login(
    data: LoginRequest,
    session: AsyncSession = Depends(get_db),
    ) -> TokenResponse:

    try:
        user = await authenticate_user(
            session=session,
            email=data.email,
            password=data.password.get_secret_value(),
        )
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        ) from exc

    except AccountDisabledError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled",
        ) from exc

    access_token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )

    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.post(
    "/change-password",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def change_user_password(
    data: ChangePasswordReqst,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Response:

    try:
        await change_password(
            session=session,
            user=current_user,
            current_password=data.current_password.get_secret_value(),
            new_password=data.new_password.get_secret_value(),
        )

    except InvalidCurrentPasswordError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        ) from exc

    except PasswordUnchangedError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from current password",
        ) from exc

    return Response(status_code=status.HTTP_204_NO_CONTENT)