import jwt
from datetime import timedelta

import pytest
from httpx import AsyncClient

from app.core.tokens import create_access_token
from app.models.user import UserRole
from tests.factories import TEST_PASSWORD, TEST_PASSWORD_HASH, make_user, make_organization

from app.core.config import settings

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Basic abc"},
    ],
)
async def test_auth_me_rejects_missing_or_non_bearer_credentials(
    client: AsyncClient,
    headers: dict[str, str],
) -> None:
    response = await client.get(
        "/api/v1/auth/me",
        headers=headers,
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


async def test_auth_me_rejects_garbage_token(
    client: AsyncClient,
) -> None:
    response = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer invalid-token"},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


async def test_auth_me_rejects_expired_token(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(db_session)

    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
        expires_delta=timedelta(seconds=-1),
    )

    response = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


async def test_auth_me_returns_current_user(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(db_session)

    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )

    response = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200

    body = response.json()

    assert body["id"] == user.id
    assert body["email"] == user.email
    assert body["role"] == user.role.value
    assert body["organization_id"] == user.organization_id
    assert body["is_active"] is True
    assert body["phone"] == user.phone

    assert "hash_password" not in body
    assert TEST_PASSWORD_HASH not in response.text
    assert "permissions" not in body


async def test_auth_me_rejects_nonexistent_user(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(db_session)

    token = create_access_token(
        user_id=user.id + 100000,
        role=user.role,
        organization_id=user.organization_id,
    )

    response = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


async def test_auth_me_rejects_inactive_user(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(
        db_session,
        is_active=False,
    )

    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )

    response = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Account is disabled"


async def test_auth_me_rejects_stale_role(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(
        db_session,
        role=UserRole.ADMIN,
    )

    token = create_access_token(
        user_id=user.id,
        role=UserRole.ADMIN,
        organization_id=user.organization_id,
    )

    user.role = UserRole.DOCTOR
    await db_session.flush()

    response = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


async def test_auth_me_rejects_stale_organization(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(db_session)

    original_organization_id = user.organization_id

    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=original_organization_id,
    )

    new_organization = await make_organization(db_session)

    user.organization_id = new_organization.id
    await db_session.flush()

    response = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401



async def test_login_success(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": user.email,
            "password": TEST_PASSWORD,
        },
    )

    assert response.status_code == 200

    body = response.json()

    assert body["token_type"] == "bearer"
    assert body["expires_in"] == settings.access_token_expire_minutes * 60
    assert isinstance(body["access_token"], str)
    assert len(body["access_token"].split(".")) == 3

    payload = jwt.decode(
        body["access_token"],
        settings.jwt_secret_key.get_secret_value(),
        algorithms=[settings.jwt_algorithm],
    )

    assert payload["sub"] == str(user.id)
    assert payload["role"] == UserRole.OWNER.value
    assert payload["organization_id"] == user.organization_id
    assert "iat" in payload
    assert "exp" in payload
    assert "jti" in payload


async def test_login_rejects_wrong_password(
        client: AsyncClient,
        db_session,
) -> None:
    user = await make_user(
        db_session
    )

    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": user.email,
            "password": "WrongPassword123",
        },
    )

    assert response.status_code == 401
    assert response.json() == {
        "detail": "Invalid email or password",
    }

async def test_login_rejects_unknown_email(
        client: AsyncClient,
) -> None:
    response = await client.post(
        "api/v1/auth/login",
        json={
            "email": "unknwon@example.com",
            "password": "TestPassword123!",
        },
    )

    assert response.status_code == 401
    assert response.json() == {
        "detail": "Invalid email or password"
    }


async def test_login_rejects_inactive_user(
    client: AsyncClient,
    db_session,
) -> None:
    
    user = await make_user(
        db_session,
        is_active=False,
    )

    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": user.email,
            "password": TEST_PASSWORD,
        },
    )

    assert response.status_code == 403
    assert response.json() == {
        "detail": "Account is disabled",
    }


async def test_login_rejects_missing_fields(
        client: AsyncClient,
) -> None :

    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "test@example.com",
        },
    )

    assert response.status_code == 422


    response = await client.post(
        "/api/v1/auth/login",
        json={
            "password": TEST_PASSWORD
        },
    )

    assert response.status_code == 422


async def test_login_rejects_invalid_email(
    client: AsyncClient,
) -> None:

    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "not-a-valid-email",
            "password": TEST_PASSWORD,
        },
    )

    assert response.status_code == 422


async def test_login_validation_does_not_leak_password(
    client: AsyncClient,
) -> None:
    password = "MySecretPassword123!"

    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "invalid-email",
            "password": password,
        },
    )

    assert response.status_code == 422
    assert password not in response.text

async def test_registration_login_and_auth_me(
    client: AsyncClient,
) -> None:
    registration_data = {
    "organization_name": "Login Flow Dental Clinic",
    "organization_type": "clinic",
    "timezone": "Asia/Kolkata",
    "owner_email": "login-flow@example.com",
    "owner_password": TEST_PASSWORD,
    }

    registration_response = await client.post(
        "/api/v1/auth/register",
        json=registration_data,
    )

    print(registration_response.json())

    assert registration_response.status_code == 201

    owner = registration_response.json()["owner"]
    organization = registration_response.json()["organization"]

    login_response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": owner["email"],
            "password": TEST_PASSWORD,
        },
    )

    assert login_response.status_code == 200

    access_token = login_response.json()["access_token"]

    me_response = await client.get(
        "/api/v1/auth/me",
        headers={
            "Authorization": f"Bearer {access_token}",
        },
    )

    assert me_response.status_code == 200

    current_user = me_response.json()

    assert current_user["id"] == owner["id"]
    assert current_user["email"] == owner["email"]
    assert current_user["role"] == "owner"
    assert current_user["organization_id"] == organization["id"]