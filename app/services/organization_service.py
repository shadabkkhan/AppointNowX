
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    OrganizationNotFoundError,
    PhoneNumberInUseError,
)
from app.models.organization import Organization
from app.models.user import User
from app.schemas.organizations import OrganizationUpdateReqst


async def get_organization(
    session: AsyncSession,
    current_user: User,
) -> Organization:
    organization = await session.get(
        Organization,
        current_user.organization_id,
    )

    if organization is None:
        raise OrganizationNotFoundError

    return organization


async def update_organization(
    session: AsyncSession,
    current_user: User,
    data: OrganizationUpdateReqst,
) -> Organization:
    organization = await get_organization(session, current_user)

    update_data = data.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        setattr(organization, field, value)

    try:
        await session.commit()
        await session.refresh(organization)

        return organization

    except IntegrityError as exc:
        await session.rollback()

        original_error = exc.orig
        error_code = getattr(original_error, "args", (None,))[0]
        error_message = str(original_error).lower()

        if (
            error_code == 1062
            and (
                "phone_number" in error_message
                or "call_phone_number" in error_message
            )
        ):
            raise PhoneNumberInUseError from exc

        raise

    except Exception:
        await session.rollback()
        raise


async def update_organization_appointment_durations(
    session: AsyncSession,
    current_user: User,
    appointment_duration: dict[str, int],
) -> Organization:
    organization = await get_organization(session, current_user)

    organization.appointment_duration = dict(appointment_duration)

    try:
        await session.commit()
        await session.refresh(organization)
        return organization

    except Exception:
        await session.rollback()
        raise