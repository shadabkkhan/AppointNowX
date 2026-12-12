from sqlalchemy.ext.asyncio import AsyncSession

from app.models.organization import Organization, OrganizationType

from uuid import uuid4

from app.core.security import hash_password
from app.models.user import User, UserRole

from datetime import datetime, timezone
from decimal import Decimal

from app.models.appointment import Appointment, AppointmentStatus
from app.models.doctor import Doctor

TEST_PASSWORD = "TestPassword123!"
TEST_PASSWORD_HASH = hash_password(TEST_PASSWORD)


async def make_organization(
    session: AsyncSession,
    **overrides: object,
) -> Organization:
    attributes: dict[str, object] = {
        "name": "Test Clinic",
        "type": OrganizationType.CLINIC,
        "timezone": "Asia/Kolkata",
    }

    attributes.update(overrides)

    organization = Organization(**attributes)

    session.add(organization)
    await session.flush()

    return organization


async def make_user(
    session: AsyncSession,
    *,
    organization: Organization | None = None,
    role: UserRole = UserRole.DOCTOR,
    **overrides: object,
) -> User:
    if organization is None:
        organization = await make_organization(session)

    attributes: dict[str, object] = {
        "email": f"test-{uuid4().hex}@example.com",
        "hash_password": TEST_PASSWORD_HASH,
        "role": role,
        "is_active": True,
        "is_verified": True,
        "organization": organization,
    }

    attributes.update(overrides)

    user = User(**attributes)

    session.add(user)
    await session.flush()

    return user


async def make_appointment(
    session: AsyncSession,
    *,
    organization: Organization,
    doctor: Doctor,
    patient_name: str,
    patient_phone: str,
    appointment_type: str,
    scheduled_start: datetime,
    scheduled_end: datetime,
    timezone: str,
    status: AppointmentStatus,
    amount: Decimal = Decimal("0.00"),
) -> Appointment:
    appointment = Appointment(
        organization_id=organization.id,
        doctor_id=doctor.id,
        patient_name=patient_name,
        patient_phone=patient_phone,
        appointment_type=appointment_type,
        scheduled_start=scheduled_start,
        scheduled_end=scheduled_end,
        timezone=timezone,
        amount=amount,
        status=status,
    )

    session.add(appointment)
    await session.flush()

    return appointment