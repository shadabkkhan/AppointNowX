from uuid import uuid4
import pytest
from sqlalchemy import select

from app.models.doctor import Doctor
from app.models.user import User, UserRole
from tests.factories import make_user, make_organization, TEST_PASSWORD
from app.core.tokens import create_access_token


pytestmark = pytest.mark.anyio


def auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )
    return {"Authorization": f"Bearer {token}"}


async def create_doctor(client, owner: User, email: str) -> int:
    response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        json={
            "email": email,
            "password": TEST_PASSWORD,
            "name": "Dr Availability",
            "speciality": "Dentistry",
        },
    )

    assert response.status_code == 201, response.text
    return response.json()["id"]


def valid_schedule() -> dict:
    return {
        "monday": [
            {"start": "14:00", "end": "17:00"},
            {"start": "09:00", "end": "12:00"},
        ],
        "wednesday": [
            {"start": "10:00", "end": "16:00"},
        ],
    }


@pytest.mark.parametrize("role", [UserRole.OWNER, UserRole.ADMIN])
async def test_owner_and_admin_can_set_and_read_schedule(
    client,
    db_session,
    role,
):
    organization = await make_organization(db_session)

    owner = await make_user(
        db_session,
        organization=organization,
        role=UserRole.OWNER,
    )

    doctor_id = await create_doctor(
        client, owner, "availability-doctor@example.com"
    )

    editor = owner
    if role == UserRole.ADMIN:
        editor = await make_user(
            db_session,
            organization=organization,
            role=UserRole.ADMIN,
        )

    response = await client.put(
        f"/api/v1/doctors/{doctor_id}/working-schedule",
        headers=auth_headers(editor),
        json=valid_schedule(),
    )

    assert response.status_code == 200, response.text

    schedule = response.json()["working_schedule"]

    assert schedule["monday"] == [
        {"start": "09:00", "end": "12:00"},
        {"start": "14:00", "end": "17:00"},
    ]
    assert schedule["wednesday"] == [
        {"start": "10:00", "end": "16:00"},
    ]
    assert schedule["tuesday"] == []
    assert schedule["thursday"] == []
    assert schedule["friday"] == []
    assert schedule["saturday"] == []
    assert schedule["sunday"] == []

    get_response = await client.get(
        f"/api/v1/doctors/{doctor_id}/availability",
        headers=auth_headers(editor),
    )

    assert get_response.status_code == 200
    assert get_response.json()["working_schedule"] == schedule


async def test_working_schedule_put_replaces_previous_schedule(
    client,
    db_session,
):
    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(
        client, owner, "replace-schedule@example.com"
    )

    first_response = await client.put(
        f"/api/v1/doctors/{doctor_id}/working-schedule",
        headers=auth_headers(owner),
        json=valid_schedule(),
    )
    assert first_response.status_code == 200

    replacement = {
        "friday": [
            {"start": "11:00", "end": "15:00"},
        ],
    }

    second_response = await client.put(
        f"/api/v1/doctors/{doctor_id}/working-schedule",
        headers=auth_headers(owner),
        json=replacement,
    )

    assert second_response.status_code == 200, second_response.text

    schedule = second_response.json()["working_schedule"]

    assert schedule["friday"] == [
        {"start": "11:00", "end": "15:00"},
    ]
    assert schedule["monday"] == []
    assert schedule["wednesday"] == []


@pytest.mark.parametrize(
    "schedule",
    [
        {
            "monday": [
                {"start": "13:00", "end": "09:00"},
            ],
        },
        {
            "monday": [
                {"start": "09:00", "end": "13:00"},
                {"start": "12:00", "end": "14:00"},
            ],
        },
        {
            "monday": [
                {"start": "9:00", "end": "13:00"},
            ],
        },
        {
            "monday": [
                {"start": "25:00", "end": "26:00"},
            ],
        },
        {
            "funday": [
                {"start": "09:00", "end": "13:00"},
            ],
        },
        {
            "monday": [
                {"start": "06:00", "end": "07:00"},
                {"start": "08:00", "end": "09:00"},
                {"start": "10:00", "end": "11:00"},
                {"start": "12:00", "end": "13:00"},
                {"start": "14:00", "end": "15:00"},
            ],
        },
        {
            "monday": [
                {
                    "start": "09:00",
                    "end": "13:00",
                    "extra": "not allowed",
                },
            ],
        },
    ],
)
async def test_invalid_working_schedule_returns_422(
    client,
    db_session,
    schedule,
):
    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(
        client, owner, f"invalid-schedule-{uuid4().hex}@example.com"
    )

    response = await client.put(
        f"/api/v1/doctors/{doctor_id}/working-schedule",
        headers=auth_headers(owner),
        json=schedule,
    )

    assert response.status_code == 422


async def test_doctor_can_read_own_availability_but_cannot_edit(
    client,
    db_session,
):
    owner = await make_user(db_session, role=UserRole.OWNER)

    doctor_id = await create_doctor(
        client, owner, "own-availability@example.com"
    )

    doctor_user = await db_session.scalar(
        select(User).where(User.email == "own-availability@example.com")
    )
    assert doctor_user is not None

    own_response = await client.get(
        f"/api/v1/doctors/{doctor_id}/availability",
        headers=auth_headers(doctor_user),
    )
    assert own_response.status_code == 200

    schedule_response = await client.put(
        f"/api/v1/doctors/{doctor_id}/working-schedule",
        headers=auth_headers(doctor_user),
        json=valid_schedule(),
    )
    assert schedule_response.status_code == 403

    settings_response = await client.patch(
        f"/api/v1/doctors/{doctor_id}/availability-settings",
        headers=auth_headers(doctor_user),
        json={"walk_in": True},
    )
    assert settings_response.status_code == 403

    colleague_id = await create_doctor(
        client, owner, "colleague-availability@example.com"
    )

    colleague_response = await client.get(
        f"/api/v1/doctors/{colleague_id}/availability",
        headers=auth_headers(doctor_user),
    )
    assert colleague_response.status_code == 403


@pytest.mark.parametrize(
    "method,path_suffix,payload",
    [
        ("get", "availability", None),
        (
            "put",
            "working-schedule",
            {"monday": [{"start": "09:00", "end": "13:00"}]},
        ),
        (
            "patch",
            "availability-settings",
            {"walk_in": True},
        ),
    ],
)
async def test_other_organization_cannot_access_doctor_availability(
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
    owner_b = await make_user(
        db_session,
        organization=organization_b,
        role=UserRole.OWNER,
    )

    doctor_id = await create_doctor(
        client, owner_a, "cross-org-availability@example.com"
    )

    url = f"/api/v1/doctors/{doctor_id}/{path_suffix}"

    if method == "get":
        response = await client.get(
            url,
            headers=auth_headers(owner_b),
        )
    elif method == "put":
        response = await client.put(
            url,
            headers=auth_headers(owner_b),
            json=payload,
        )
    else:
        response = await client.patch(
            url,
            headers=auth_headers(owner_b),
            json=payload,
        )

    assert response.status_code == 404


async def test_availability_settings_validation_and_persistence(
    client,
    db_session,
):
    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(
        client, owner, "availability-settings@example.com"
    )

    url = f"/api/v1/doctors/{doctor_id}/availability-settings"
    headers = auth_headers(owner)

    invalid_timezone = await client.patch(
        url,
        headers=headers,
        json={"timezone": "Invalid/Timezone"},
    )
    assert invalid_timezone.status_code == 422

    invalid_patient_limit = await client.patch(
        url,
        headers=headers,
        json={"max_patient_per_day": 0},
    )
    assert invalid_patient_limit.status_code == 422

    valid_update = await client.patch(
        url,
        headers=headers,
        json={
            "timezone": "America/New_York",
            "max_patient_per_day": 20,
            "walk_in": True,
            "on_leave": True,
        },
    )

    assert valid_update.status_code == 200, valid_update.text

    data = valid_update.json()
    assert data["effective_timezone"] == "America/New_York"
    assert data["max_patient_per_day"] == 20
    assert data["walk_in"] is True
    assert data["on_leave"] is True

    toggle_response = await client.patch(
        url,
        headers=headers,
        json={"on_leave": False},
    )

    assert toggle_response.status_code == 200
    assert toggle_response.json()["on_leave"] is False

    doctor = await db_session.scalar(
        select(Doctor).where(Doctor.id == doctor_id)
    )
    assert doctor is not None
    assert doctor.timezone == "America/New_York"
    assert doctor.max_patient_per_day == 20
    assert doctor.walk_in is True
    assert doctor.on_leave is False
