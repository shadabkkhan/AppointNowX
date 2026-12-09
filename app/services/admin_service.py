from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    AdminNotFoundError,
    AdminSelfModificationError,
    EmailAlreadyRegisteredError,
)

from app.core.security import hash_password
from app.models.user import UserRole, User
from app.schemas.admins import AdminCreateReqst


async def create_admin(
        session: AsyncSession,
        current_user: User,
        data: AdminCreateReqst,
) -> User:
    try:
        admin = User(
            email=str(data.email),
            hash_password=hash_password(
                data.password.get_secret_value()
            ),
            phone=data.phone,
            role=UserRole.ADMIN,
            is_active=True,
            is_verified=False,
            organization_id=current_user.organization_id,
        )

        session.add(admin)
        await session.flush()
        await session.commit()
        await session.refresh(admin)

        return admin

    except IntegrityError as exc:
        await session.rollback()

        original_error = exc.orig
        error_code = getattr(original_error, "args", (None,))[0]
        error_message = str(original_error).lower()

        if error_code == 1062 and "users.email" in error_message:
            raise EmailAlreadyRegisteredError(
                "An account with this email already exists."
            ) from exc

        raise 

    except Exception:
        await session.rollback()
        raise


async def list_admins(
        session: AsyncSession,
        current_user: User,
) -> list[User]:
    statement = (
        select(User)
        .where(
            User.organization_id == current_user.organization_id,
            User.role == UserRole.ADMIN,
        )
        .order_by(User.email)
    )

    result = await session.execute(statement)

    return list(result.scalars().all())



async def set_admin_active(
        session: AsyncSession,
        current_user: User,
        admin_id: int,
        is_active: bool,
) -> User:
    if admin_id == current_user.id:
        raise AdminSelfModificationError


    statement = select(User).where(
        User.id == admin_id,
        User.organization_id == current_user.organization_id,
        User.role == UserRole.ADMIN,
    )

    result = await session.execute(statement)
    admin = result.scalar_one_or_none()


    if admin is None:
        raise AdminNotFoundError

    try:
        admin.is_active = is_active

        await session.commit()
        await session.refresh(admin)

        return admin 

    except Exception:
        await session.rollback()
        raise



async def deactivate_admin(
    session: AsyncSession,
    current_user: User,
    admin_id: int,
) -> User:
    return await set_admin_active(
        session=session,
        current_user=current_user,
        admin_id=admin_id,
        is_active=False,
    )


async def reactivate_admin(
    session: AsyncSession,
    current_user: User,
    admin_id: int,
) -> User:
    return await set_admin_active(
        session=session,
        current_user=current_user,
        admin_id=admin_id,
        is_active=True,
    )