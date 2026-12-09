
import pytest

from sqlalchemy import func, select

from app.core.tokens import create_access_token
from app.models.user import User, UserRole
from tests.factories import (
    TEST_PASSWORD,
    make_organization,
    make_user,
)


pytestmark = pytest.mark.anyio


def auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )
    return {"Authorization": f"Bearer {token}"}


async def create_admin(
    client,
    owner: User,
    *,
    email: str,
    password: str = TEST_PASSWORD,
) -> dict:
    response = await client.post(
        "/api/v1/admins",
        headers=auth_headers(owner),
        json={
            "email": email,
            "password": password,
        },
    )

    assert response.status_code == 201, response.text
    return response.json()


async def test_owner_can_create_admin_and_admin_can_login(
    client,
    db_session,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    response = await client.post(
        "/api/v1/admins",
        headers=auth_headers(owner),
        json={
            "email": "new-admin@example.com",
            "password": TEST_PASSWORD,
            "phone": "+91 98765 43210",
        },
    )

    assert response.status_code == 201, response.text

    data = response.json()

    assert data["email"] == "new-admin@example.com"
    assert data["phone"] == "+919876543210"
    assert data["role"] == UserRole.ADMIN.value
    assert data["is_active"] is True
    assert "id" in data
    assert "created_at" in data
    assert "hash_password" not in data
    assert "permissions" not in data

    admin = await db_session.scalar(
        select(User).where(User.id == data["id"])
    )

    assert admin is not None
    assert admin.organization_id == owner.organization_id
    assert admin.role == UserRole.ADMIN
    assert admin.is_active is True
    assert admin.is_verified is False

    login_response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "new-admin@example.com",
            "password": TEST_PASSWORD,
        },
    )

    assert login_response.status_code == 200

    token = login_response.json()["access_token"]

    me_response = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert me_response.status_code == 200
    assert me_response.json()["id"] == data["id"]
    assert me_response.json()["role"] == UserRole.ADMIN.value


async def test_owner_can_only_list_admins_from_own_organization(
    client,
    db_session,
):
    organization_a = await make_organization(db_session)
    organization_b = await make_organization(db_session)

    owner_a = await make_user(
        db_session,
        organization=organization_a,
        role=UserRole.OWNER,
    )
    owner_b = await make_user(
        db_session,
        organization=organization_b,
        role=UserRole.OWNER,
    )

    admin_a = await create_admin(
        client,
        owner_a,
        email="admin-a@example.com",
    )
    admin_b = await create_admin(
        client,
        owner_b,
        email="admin-b@example.com",
    )

    response = await client.get(
        "/api/v1/admins",
        headers=auth_headers(owner_a),
    )

    assert response.status_code == 200

    data = response.json()

    assert len(data) == 1
    assert data[0]["id"] == admin_a["id"]
    assert data[0]["id"] != admin_b["id"]
    assert "hash_password" not in data[0]
    assert "permissions" not in data[0]


async def test_admin_list_is_ordered_by_email(
    client,
    db_session,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    await create_admin(
        client,
        owner,
        email="zebra@example.com",
    )
    await create_admin(
        client,
        owner,
        email="alpha@example.com",
    )
    await create_admin(
        client,
        owner,
        email="middle@example.com",
    )

    response = await client.get(
        "/api/v1/admins",
        headers=auth_headers(owner),
    )

    assert response.status_code == 200

    emails = [
        admin["email"]
        for admin in response.json()
    ]

    assert emails == [
        "alpha@example.com",
        "middle@example.com",
        "zebra@example.com",
    ]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/admins"),
        ("GET", "/api/v1/admins"),
        ("POST", "/api/v1/admins/1/deactivate"),
        ("POST", "/api/v1/admins/1/reactivate"),
    ],
)
@pytest.mark.parametrize(
    "role",
    [UserRole.ADMIN, UserRole.DOCTOR],
)
async def test_only_owner_can_manage_admins(
    client,
    db_session,
    method,
    path,
    role,
):
    user = await make_user(
        db_session,
        role=role,
    )

    response = await client.request(
        method,
        path,
        headers=auth_headers(user),
        json=(
            {
                "email": "forbidden-admin@example.com",
                "password": TEST_PASSWORD,
            }
            if method == "POST" and path == "/api/v1/admins"
            else None
        ),
    )

    assert response.status_code == 403


async def test_admin_management_requires_authentication(client):
    response = await client.get("/api/v1/admins")

    assert response.status_code == 401


async def test_duplicate_email_returns_409_without_creating_admin(
    client,
    db_session,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    existing_user = await make_user(
        db_session,
        organization=await make_organization(db_session),
        role=UserRole.DOCTOR,
        email="duplicate-admin@example.com",
    )

    response = await client.post(
        "/api/v1/admins",
        headers=auth_headers(owner),
        json={
            "email": existing_user.email,
            "password": TEST_PASSWORD,
        },
    )

    assert response.status_code == 409

    admin_count = await db_session.scalar(
        select(func.count(User.id)).where(
            User.organization_id == owner.organization_id,
            User.role == UserRole.ADMIN,
        )
    )

    assert admin_count == 0


@pytest.mark.parametrize(
    "extra_field",
    [
        {"role": "owner"},
        {"organization_id": 999},
        {"is_active": False},
        {"permissions": {"all": True}},
        {"hash_password": "some-hash"},
    ],
)
async def test_admin_creation_rejects_forbidden_fields(
    client,
    db_session,
    extra_field,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    payload = {
        "email": "forbidden-field@example.com",
        "password": TEST_PASSWORD,
        **extra_field,
    }

    response = await client.post(
        "/api/v1/admins",
        headers=auth_headers(owner),
        json=payload,
    )

    assert response.status_code == 422


async def test_owner_cannot_modify_own_account(
    client,
    db_session,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    deactivate_response = await client.post(
        f"/api/v1/admins/{owner.id}/deactivate",
        headers=auth_headers(owner),
    )

    reactivate_response = await client.post(
        f"/api/v1/admins/{owner.id}/reactivate",
        headers=auth_headers(owner),
    )

    assert deactivate_response.status_code == 400
    assert reactivate_response.status_code == 400

    assert owner.is_active is True


@pytest.mark.parametrize(
    "target_role",
    [
        UserRole.OWNER,
        UserRole.DOCTOR,
    ],
)
async def test_owner_cannot_modify_non_admin_accounts(
    client,
    db_session,
    target_role,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    target = await make_user(
    db_session,
    organization=owner.organization,
    role=target_role,
    )

    response = await client.post(
        f"/api/v1/admins/{target.id}/deactivate",
        headers=auth_headers(owner),
    )

    assert response.status_code == 404
    assert target.is_active is True


async def test_owner_cannot_modify_another_organizations_admin(
    client,
    db_session,
):
    organization_a = await make_organization(db_session)
    organization_b = await make_organization(db_session)

    owner_a = await make_user(
        db_session,
        organization=organization_a,
        role=UserRole.OWNER,
    )
    owner_b = await make_user(
        db_session,
        organization=organization_b,
        role=UserRole.OWNER,
    )

    admin_data = await create_admin(
        client,
        owner_b,
        email="isolated-admin@example.com",
    )

    response = await client.post(
        f"/api/v1/admins/{admin_data['id']}/deactivate",
        headers=auth_headers(owner_a),
    )

    assert response.status_code == 404

    admin = await db_session.scalar(
        select(User).where(User.id == admin_data["id"])
    )

    assert admin is not None
    assert admin.is_active is True


async def test_deactivate_reactivate_and_token_behaviour(
    client,
    db_session,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    admin_data = await create_admin(
        client,
        owner,
        email="toggle-admin@example.com",
    )

    admin_id = admin_data["id"]

    login_response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "toggle-admin@example.com",
            "password": TEST_PASSWORD,
        },
    )

    assert login_response.status_code == 200

    admin_token = login_response.json()["access_token"]
    admin_headers = {
        "Authorization": f"Bearer {admin_token}"
    }

    deactivate_response = await client.post(
        f"/api/v1/admins/{admin_id}/deactivate",
        headers=auth_headers(owner),
    )

    assert deactivate_response.status_code == 200
    assert deactivate_response.json()["is_active"] is False

    # Deactivation is idempotent.
    second_deactivate_response = await client.post(
        f"/api/v1/admins/{admin_id}/deactivate",
        headers=auth_headers(owner),
    )

    assert second_deactivate_response.status_code == 200
    assert second_deactivate_response.json()["is_active"] is False

    # Existing token must no longer authenticate an inactive account.
    me_response = await client.get(
        "/api/v1/auth/me",
        headers=admin_headers,
    )

    assert me_response.status_code == 403

    disabled_login_response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "toggle-admin@example.com",
            "password": TEST_PASSWORD,
        },
    )

    assert disabled_login_response.status_code == 403

    reactivate_response = await client.post(
        f"/api/v1/admins/{admin_id}/reactivate",
        headers=auth_headers(owner),
    )

    assert reactivate_response.status_code == 200
    assert reactivate_response.json()["is_active"] is True

    # Reactivation is idempotent.
    second_reactivate_response = await client.post(
        f"/api/v1/admins/{admin_id}/reactivate",
        headers=auth_headers(owner),
    )

    assert second_reactivate_response.status_code == 200
    assert second_reactivate_response.json()["is_active"] is True

    # The same token works again because the account is active.
    restored_me_response = await client.get(
        "/api/v1/auth/me",
        headers=admin_headers,
    )

    assert restored_me_response.status_code == 200
    assert restored_me_response.json()["id"] == admin_id
