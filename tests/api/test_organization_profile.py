
import pytest
from httpx import AsyncClient

from app.core.tokens import create_access_token
from app.models.user import UserRole
from tests.factories import make_user, make_organization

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
