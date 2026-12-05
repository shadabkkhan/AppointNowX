from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import(
    AccountDisabledError,
    InvalidCredentialsError
)

from app.core.exceptions import (
    InvalidCurrentPasswordError,
    PasswordUnchangedError,
)

from app.core.security import hash_password, verify_password
from app.models.user import User


# pass is Not for production it will be used when the login attempts uses an unkown email.
DUMMY_PASS_HASH = hash_password(
    "AppointNowX-dummy-password-never-going-to-use-in-producction-login"
)

async def authenticate_user(
        session: AsyncSession,
        email: str,
        password: str,
) -> User:
    clean_email = email.strip().lower()

    result = await session.execute(
        select(User).where(
            User.email == clean_email
        )
    )

    user = result.scalar_one_or_none()

    if user is None:
        verify_password(password, DUMMY_PASS_HASH)
        raise InvalidCredentialsError


    pass_is_valid = verify_password(
        password,
        user.hash_password,
    )

    if not pass_is_valid:
        raise InvalidCredentialsError

    if not user.is_active:
        raise AccountDisabledError

    return user


async def change_password(
    session: AsyncSession,
    user: User,
    current_password: str,
    new_password: str,
) -> None:

    if not verify_password(current_password, user.hash_password):
        raise InvalidCurrentPasswordError

    if current_password == new_password:
        raise PasswordUnchangedError

    try:
        user.hash_password = hash_password(new_password)
        await session.commit()

    except Exception:
        await session.rollback()
        raise