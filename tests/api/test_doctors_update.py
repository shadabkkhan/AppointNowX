
import pytest
from sqlalchemy import select

from app.core.tokens import create_access_token
from app.models.user import User, UserRole
from tests.factories import TEST_PASSWORD, make_organization, make_user
from app.models.doctor import Doctor


pytestmark = pytest.mark.anyio


def auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )
    return {"Authorization": f"Bearer {token}"}


async def create_doctor(client, db_session, owner: User) -> tuple[int, User]:
    response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        json={
            "email": f"doctor-{owner.id}-{owner.organization_id}@example.com",
            "password": TEST_PASSWORD,
            "name": "Dr Update Target",
            "speciality": "Dentistry",
            "bio": "Original bio",
            "languages": ["English"],
        },
    )

    assert response.status_code == 201

    doctor_id = response.json()["id"]
    doctor_user = await db_session.scalar(
        select(User).where(User.id == response.json()["user_id"])
    )

    assert doctor_user is not None
    return doctor_id, doctor_user


@pytest.mark.parametrize("role", [UserRole.OWNER, UserRole.ADMIN])
async def test_owner_and_admin_can_partially_update_doctor(
    client, db_session, role
):
    organization = await make_organization(db_session)

    owner = await make_user(
        db_session,
        organization=organization,
        role=UserRole.OWNER,
    )
    actor = (
        owner
        if role == UserRole.OWNER
        else await make_user(
            db_session,
            organization=organization,
            role=UserRole.ADMIN,
        )
    )

    doctor_id, _ = await create_doctor(client, db_session, owner)

    response = await client.patch(
        f"/api/v1/doctors/{doctor_id}",
        headers=auth_headers(actor),
        json={"bio": "Updated bio"},
    )

    assert response.status_code == 200
    assert response.json()["bio"] == "Updated bio"
    assert response.json()["name"] == "Dr Update Target"
    assert response.json()["speciality"] == "Dentistry"


async def test_doctor_cannot_update_profile(client, db_session):
    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id, doctor_user = await create_doctor(client, db_session, owner)

    response = await client.patch(
        f"/api/v1/doctors/{doctor_id}",
        headers=auth_headers(doctor_user),
        json={"bio": "Unauthorized update"},
    )

    assert response.status_code == 403


@pytest.mark.parametrize(
    "forbidden_field",
    ["user_id", "organization_id", "email"],
)
async def test_doctor_update_rejects_forbidden_fields(
    client, db_session, forbidden_field
):
    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id, _ = await create_doctor(client, db_session, owner)

    response = await client.patch(
        f"/api/v1/doctors/{doctor_id}",
        headers=auth_headers(owner),
        json={
            "bio": "Updated bio",
            forbidden_field: "forbidden-value",
        },
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    ("method", "path_suffix", "payload"),
    [
        ("patch", "", {"bio": "Cross-organization update"}),
        ("post", "/deactivate", None),
    ],
)
async def test_cross_organization_admin_cannot_modify_doctor(
    client,
    db_session,
    method,
    path_suffix,
    payload,
):
    organization_a = await make_organization(db_session)
    organization_b = await make_organization(db_session)

    owner_a = await make_user(
        db_session,
        organization=organization_a,
        role=UserRole.OWNER,
    )
    admin_b = await make_user(
        db_session,
        organization=organization_b,
        role=UserRole.ADMIN,
    )

    doctor_id, _ = await create_doctor(client, db_session, owner_a)

    request_method = getattr(client, method)
    response = await request_method(
        f"/api/v1/doctors/{doctor_id}{path_suffix}",
        headers=auth_headers(admin_b),
        json=payload,
    )

    assert response.status_code == 404


async def test_deactivation_invalidates_existing_token_and_reactivation_restores_login(
    client, db_session
):
    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id, doctor_user = await create_doctor(client, db_session, owner)

    doctor_headers = auth_headers(doctor_user)

    deactivate_response = await client.post(
        f"/api/v1/doctors/{doctor_id}/deactivate",
        headers=auth_headers(owner),
    )
    assert deactivate_response.status_code == 200

    # The token issued before deactivation must now be rejected.
    me_response = await client.get(
        "/api/v1/auth/me",
        headers=doctor_headers,
    )
    assert me_response.status_code == 403

    # Login must also reject the inactive account.
    inactive_login = await client.post(
        "/api/v1/auth/login",
        json={
            "email": doctor_user.email,
            "password": TEST_PASSWORD,
        },
    )
    assert inactive_login.status_code == 403

    reactivate_response = await client.post(
        f"/api/v1/doctors/{doctor_id}/reactivate",
        headers=auth_headers(owner),
    )
    assert reactivate_response.status_code == 200

    active_login = await client.post(
        "/api/v1/auth/login",
        json={
            "email": doctor_user.email,
            "password": TEST_PASSWORD,
        },
    )
    assert active_login.status_code == 200


async def test_doctor_cannot_deactivate_doctor(client, db_session):
    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id, doctor_user = await create_doctor(client, db_session, owner)

    response = await client.post(
        f"/api/v1/doctors/{doctor_id}/deactivate",
        headers=auth_headers(doctor_user),
    )

    assert response.status_code == 403


@pytest.mark.parametrize("role", [UserRole.OWNER, UserRole.ADMIN])
async def test_owner_and_admin_can_update_doctor_appointment_durations(
    client,
    db_session,
    role: UserRole,
) -> None:
    organization = await make_organization(db_session)

    owner = await make_user(
        db_session,
        organization=organization,
        role=UserRole.OWNER,
    )

    actor = (
        owner
        if role == UserRole.OWNER
        else await make_user(
            db_session,
            organization=organization,
            role=UserRole.ADMIN,
        )
    )

    doctor_id, _ = await create_doctor(client, db_session, owner)
    durations = {"consultation": 30, "cleaning": 45}

    response = await client.put(
        f"/api/v1/doctors/{doctor_id}/appointment-durations",
        headers=auth_headers(actor),
        json={"appointment_duration": durations},
    )

    assert response.status_code == 200

    doctor = await db_session.scalar(
        select(Doctor).where(Doctor.id == doctor_id)
    )
    assert doctor is not None
    assert doctor.appointment_duration == durations


async def test_empty_doctor_appointment_durations_clear_override(
    client,
    db_session,
) -> None:
    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id, _ = await create_doctor(client, db_session, owner)

    set_response = await client.put(
        f"/api/v1/doctors/{doctor_id}/appointment-durations",
        headers=auth_headers(owner),
        json={
            "appointment_duration": {
                "consultation": 30,
            }
        },
    )
    assert set_response.status_code == 200

    clear_response = await client.put(
        f"/api/v1/doctors/{doctor_id}/appointment-durations",
        headers=auth_headers(owner),
        json={"appointment_duration": {}},
    )
    assert clear_response.status_code == 200

    doctor = await db_session.scalar(
        select(Doctor).where(Doctor.id == doctor_id)
    )
    assert doctor is not None
    assert doctor.appointment_duration is None


async def test_cross_organization_admin_cannot_update_doctor_durations(
    client,
    db_session,
) -> None:
    organization_a = await make_organization(db_session)
    organization_b = await make_organization(db_session)

    owner_a = await make_user(
        db_session,
        organization=organization_a,
        role=UserRole.OWNER,
    )
    admin_b = await make_user(
        db_session,
        organization=organization_b,
        role=UserRole.ADMIN,
    )

    doctor_id, _ = await create_doctor(client, db_session, owner_a)

    response = await client.put(
        f"/api/v1/doctors/{doctor_id}/appointment-durations",
        headers=auth_headers(admin_b),
        json={"appointment_duration": {"consultation": 30}},
    )

    assert response.status_code == 404