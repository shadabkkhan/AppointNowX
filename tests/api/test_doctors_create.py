import pytest
from sqlalchemy import select

from app.core.security import verify_password
from app.models.doctor import Doctor
from app.models.user import User, UserRole
from tests.factories import make_user, TEST_PASSWORD, make_organization
from app.core.tokens import create_access_token


pytestmark = pytest.mark.anyio


def auth_headers(user):
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("role", [UserRole.OWNER, UserRole.ADMIN])
async def test_owner_and_admin_can_create_doctor(client, db_session, role):
    creator = await make_user(db_session, role=role)
    email = "newdoctor@example.com"

    response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(creator),
        json={
            "email": email,
            "password": TEST_PASSWORD,
            "name": "Dr New Doctor",
            "speciality": "Dentistry",
        },
    )

    assert response.status_code == 201
    assert response.json()["email"] == email
    assert "hash_password" not in response.json()
    assert "password" not in response.json()

    user = await db_session.scalar(
        select(User).where(User.email == email)
    )
    assert user is not None
    assert user.role == UserRole.DOCTOR
    assert user.organization_id == creator.organization_id
    assert verify_password(TEST_PASSWORD, user.hash_password)

    doctor = await db_session.scalar(
        select(Doctor).where(Doctor.user_id == user.id)
    )
    assert doctor is not None


async def test_doctor_cannot_create_another_doctor(client, db_session):
    user = await make_user(db_session, role=UserRole.DOCTOR)

    response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(user),
        json={
            "email": "newdoctor@example.com",
            "password": TEST_PASSWORD,
            "name": "Dr New Doctor",
            "speciality": "Dentistry",
        },
    )

    assert response.status_code == 403


async def test_create_doctor_requires_authentication(client):
    response = await client.post(
        "/api/v1/doctors",
        json={
            "email": "newdoctor@example.com",
            "password": TEST_PASSWORD,
            "name": "Dr New Doctor",
            "speciality": "Dentistry",
        },
    )

    assert response.status_code == 401


async def test_dupicate_email_returns_409(client, db_session):
    create = await make_user(
        db_session,
        role=UserRole.OWNER,
        )

    response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(create),
        json={
            "email": create.email.upper(),
            "password": TEST_PASSWORD,
            "name": "Dr Duplicate",
            "speciality": "Dentistry",
        },
    )

    assert response.status_code == 409


async def test_created_doctor_can_login(client, db_session):
    create = await make_user(
        db_session,
        role=UserRole.OWNER
    )

    email = "login-doctor@gmail.com"

    create_response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(create),
        json={
            "email": email,
            "password": TEST_PASSWORD,
            "name": "DR Login",
            "speciality": "Dentistry",
        },
    )

    assert create_response.status_code == 201

    login_response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": email,
            "password": TEST_PASSWORD,
        },
    )

    assert login_response.status_code == 200
    token = login_response.json()["access_token"]

    me_response = await client.get(
        "api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert me_response.status_code == 200
    assert me_response.json()["role"] == "doctor"


@pytest.mark.parametrize("role", [UserRole.OWNER, UserRole.ADMIN])
async def test_owner_and_admin_can_read_doctor(
        client, db_session, role
):

    organization = await make_organization(db_session)
    create = await make_user(
        db_session,
        organization=organization,
        role=UserRole.OWNER,
    )
    reader = await make_user(
        db_session,
        organization=organization,
        role=role,
    )

    create_repsonse = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(create),
        json={
            "email": "read-doctor@gamil.com",
            "password": TEST_PASSWORD,
            "name": "Dr Read",
            "speciality": "Dentistry",
        },
    )
    assert create_repsonse.status_code == 201

    doctor_id = create_repsonse.json()["id"]

    response = await client.get(
        f"/api/v1/doctors/{doctor_id}",
        headers=auth_headers(reader),
    )

    assert response.status_code == 200
    assert response.json()["email"] == "read-doctor@gamil.com"
    assert "hash_password" not in response.json()


async def test_doctor_can_read_self_but_not_other_dr(client, db_session):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    first_response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        json={
            "email": "first-email@dr.com",
            "password": TEST_PASSWORD,
            "name": "Dr First",
            "speciality": "Dentistry",
        },
    )

    second_response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        json={
            "email": "second-email@dr.com",
            "password": TEST_PASSWORD,
            "name": "Dr Second",
            "speciality": "Orthopedic",
        },
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    doctor_user = await db_session.scalar(
        select(User).where(User.email == "first-email@dr.com")
    )
    assert doctor_user is not None

    own_response = await client.get(
        f"/api/v1/doctors/{first_response.json()['id']}",
        headers=auth_headers(doctor_user),
    )

    another_response = await client.get(
        f"/api/v1/doctors/{second_response.json()['id']}",
        headers=auth_headers(doctor_user),
    )

    assert own_response.status_code == 200
    assert another_response.status_code == 403


async def test_doctor_from_another_organization_gets_404(
    client, db_session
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

    create_response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(owner_a),
        json={
            "email": "other-org-doctor@example.com",
            "password": TEST_PASSWORD,
            "name": "Dr Other Org",
            "speciality": "Dentistry",
        },
    )
    assert create_response.status_code == 201

    response = await client.get(
        f"/api/v1/doctors/{create_response.json()['id']}",
        headers=auth_headers(owner_b),
    )

    assert response.status_code == 404