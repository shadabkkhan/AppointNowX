
import pytest

from app.core.tokens import create_access_token
from app.models.user import User
from tests.factories import TEST_PASSWORD, make_user


pytestmark = pytest.mark.anyio

NEW_PASSWORD = "NewTestPassword456!"


def auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )
    return {"Authorization": f"Bearer {token}"}


async def test_change_password_success(client, db_session):
    user = await make_user(db_session)

    response = await client.post(
        "/api/v1/auth/change-password",
        headers=auth_headers(user),
        json={
            "current_password": TEST_PASSWORD,
            "new_password": NEW_PASSWORD,
        },
    )

    assert response.status_code == 204

    new_login = await client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": NEW_PASSWORD},
    )
    assert new_login.status_code == 200

    old_login = await client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": TEST_PASSWORD},
    )
    assert old_login.status_code == 401


async def test_change_password_rejects_wrong_current_password(
    client, db_session
):
    user = await make_user(db_session)

    response = await client.post(
        "/api/v1/auth/change-password",
        headers=auth_headers(user),
        json={
            "current_password": "WrongCurrentPassword123!",
            "new_password": NEW_PASSWORD,
        },
    )

    assert response.status_code == 400


async def test_change_password_requires_authentication(client):
    response = await client.post(
        "/api/v1/auth/change-password",
        json={
            "current_password": TEST_PASSWORD,
            "new_password": NEW_PASSWORD,
        },
    )

    assert response.status_code == 401
