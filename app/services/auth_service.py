from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import(
    AccountDisabledError,
    InvalidCredentialsError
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
            func.lower(User.email) == clean_email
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