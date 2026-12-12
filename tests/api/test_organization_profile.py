
import pytest
from httpx import AsyncClient

from app.core.tokens import create_access_token
from app.models.user import UserRole
from tests.factories import make_user, make_organization
from app.models.organization import Organization

pytestmark = pytest.mark.anyio


def auth_headers(user) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    "role",
    [UserRole.OWNER, UserRole.ADMIN, UserRole.DOCTOR],
)
async def test_read_organization(
    client: AsyncClient,
    db_session,
    role: UserRole,
) -> None:
    user = await make_user(db_session, role=role)

    response = await client.get(
        "/api/v1/organizations/me",
        headers=auth_headers(user),
    )

    assert response.status_code == 200
    assert response.json()["id"] == user.organization_id


async def test_read_organization_requires_authentication(
    client: AsyncClient,
) -> None:
    response = await client.get("/api/v1/organizations/me")

    assert response.status_code == 401


async def test_owner_can_update_organization(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(db_session, role=UserRole.OWNER)

    response = await client.patch(
        "/api/v1/organizations/me",
        headers=auth_headers(user),
        json={"name": "Updated Dental Clinic"},
    )

    assert response.status_code == 200
    assert response.json()["name"] == "Updated Dental Clinic"


@pytest.mark.parametrize(
    "role",
    [UserRole.ADMIN, UserRole.DOCTOR],
)
async def test_non_owner_cannot_update_organization(
    client: AsyncClient,
    db_session,
    role: UserRole,
) -> None:
    user = await make_user(db_session, role=role)

    response = await client.patch(
        "/api/v1/organizations/me",
        headers=auth_headers(user),
        json={"name": "Unauthorized Update"},
    )

    assert response.status_code == 403


async def test_duplicate_organization_phone_returns_conflict(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(db_session, role=UserRole.OWNER)
    other_organization = await make_organization(db_session)

    other_organization.phone_number = "+919876543210"
    await db_session.flush()

    response = await client.patch(
        "/api/v1/organizations/me",
        headers=auth_headers(user),
        json={"phone_number": "+919876543210"},
    )

    assert response.status_code == 409


async def test_owner_can_update_organization_appointment_durations(
    client: AsyncClient,
    db_session,
) -> None:
    owner = await make_user(db_session, role=UserRole.OWNER)

    durations = {
        "consultation": 30,
        "cleaning": 45,
    }

    response = await client.put(
        "/api/v1/organizations/me/appointment-durations",
        headers=auth_headers(owner),
        json={"appointment_duration": durations},
    )

    assert response.status_code == 200
    assert response.json()["appointment_duration"] == durations

    organization = await db_session.get(
        Organization,
        owner.organization_id,
    )
    assert organization is not None
    assert organization.appointment_duration == durations


@pytest.mark.parametrize(
    "role",
    [UserRole.ADMIN, UserRole.DOCTOR],
)
async def test_non_owner_cannot_update_organization_appointment_durations(
    client: AsyncClient,
    db_session,
    role: UserRole,
) -> None:
    user = await make_user(db_session, role=role)

    response = await client.put(
        "/api/v1/organizations/me/appointment-durations",
        headers=auth_headers(user),
        json={"appointment_duration": {"consultation": 30}},
    )

    assert response.status_code == 403


@pytest.mark.parametrize(
    "durations",
    [
        {"Consultation": 30},
        {"a": 30},
        {"consultation": 0},
        {"consultation": 7},
        {"consultation": 500},
        {},
        {f"type_{index}": 30 for index in range(21)},
    ],
)
async def test_invalid_organization_appointment_durations_return_422(
    client: AsyncClient,
    db_session,
    durations: dict[str, int],
) -> None:
    owner = await make_user(db_session, role=UserRole.OWNER)

    response = await client.put(
        "/api/v1/organizations/me/appointment-durations",
        headers=auth_headers(owner),
        json={"appointment_duration": durations},
    )

    assert response.status_code == 422