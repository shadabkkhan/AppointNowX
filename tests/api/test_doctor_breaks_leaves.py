
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.tokens import create_access_token
from app.models.doctor import Doctor
from app.models.user import User, UserRole
from tests.factories import make_user, make_organization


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
            "password": "TestPassword123!",
            "name": "Dr Breaks Leaves",
            "speciality": "Dentistry",
        },
    )

    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.mark.parametrize("role", [UserRole.OWNER, UserRole.ADMIN])
async def test_owner_and_admin_can_set_break_times(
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
        client,
        owner,
        f"break-doctor-{uuid4().hex}@example.com",
    )

    editor = owner
    if role == UserRole.ADMIN:
        editor = await make_user(
            db_session,
            organization=organization,
            role=UserRole.ADMIN,
        )

    url = f"/api/v1/doctors/{doctor_id}/break-times"
    headers = auth_headers(editor)

    payload = {
        "break_times": [
            {
                "days": ["monday", "wednesday"],
                "start": "12:00",
                "end": "13:00",
                "label": "Lunch",
            },
            {
                "days": ["monday"],
                "start": "15:00",
                "end": "15:30",
            },
        ],
    }

    response = await client.put(
        url,
        headers=headers,
        json=payload,
    )

    assert response.status_code == 200, response.text

    saved_breaks = response.json()["break_times"]
    assert len(saved_breaks) == 2

    assert saved_breaks[0]["days"] == ["monday", "wednesday"]
    assert saved_breaks[0]["label"] == "Lunch"

    clear_response = await client.put(
        url,
        headers=headers,
        json={"break_times": []},
    )

    assert clear_response.status_code == 200, clear_response.text
    assert clear_response.json()["break_times"] == []

    doctor = await db_session.scalar(
        select(Doctor).where(Doctor.id == doctor_id)
    )

    assert doctor is not None
    assert doctor.break_times == []


@pytest.mark.parametrize(
    "break_times",
    [
        [
            {
                "days": ["monday"],
                "start": "13:00",
                "end": "12:00",
            },
        ],
        [
            {
                "days": ["monday"],
                "start": "09:00",
                "end": "12:00",
            },
            {
                "days": ["monday"],
                "start": "11:00",
                "end": "13:00",
            },
        ],
        [
            {
                "days": ["funday"],
                "start": "09:00",
                "end": "10:00",
            },
        ],
        [
            {
                "days": ["monday", "monday"],
                "start": "09:00",
                "end": "10:00",
            },
        ],
        [
            {
                "days": ["monday"],
                "start": "09:00",
                "end": "10:00",
                "label": "L" * 51,
            },
        ],
    ],
)
async def test_invalid_break_times_return_422(
    client,
    db_session,
    break_times,
):
    owner = await make_user(db_session, role=UserRole.OWNER)

    doctor_id = await create_doctor(
        client,
        owner,
        f"invalid-break-{uuid4().hex}@example.com",
    )

    response = await client.put(
        f"/api/v1/doctors/{doctor_id}/break-times",
        headers=auth_headers(owner),
        json={"break_times": break_times},
    )

    assert response.status_code == 422, response.text


async def test_valid_leaves_are_saved_and_invalid_leaves_rejected(
    client,
    db_session,
):
    owner = await make_user(db_session, role=UserRole.OWNER)

    doctor_id = await create_doctor(
        client,
        owner,
        f"leave-doctor-{uuid4().hex}@example.com",
    )

    url = f"/api/v1/doctors/{doctor_id}/leaves"
    headers = auth_headers(owner)

    response = await client.put(
        url,
        headers=headers,
        json={
            "leaves": [
                {
                    "start_date": "2027-02-10",
                    "end_date": "2027-02-12",
                    "reason": "Personal",
                },
                {
                    "start_date": "2027-01-05",
                    "end_date": "2027-01-06",
                },
            ],
        },
    )

    assert response.status_code == 200, response.text

    saved_leaves = response.json()["leaves"]

    assert len(saved_leaves) == 2
    assert saved_leaves[0]["start_date"] == "2027-01-05"
    assert saved_leaves[1]["start_date"] == "2027-02-10"

    invalid_payloads = [
        {
            "leaves": [
                {
                    "start_date": "2027-02-12",
                    "end_date": "2027-02-10",
                },
            ],
        },
        {
            "leaves": [
                {
                    "start_date": "2027-02-10",
                    "end_date": "2027-02-12",
                },
                {
                    "start_date": "2027-02-12",
                    "end_date": "2027-02-15",
                },
            ],
        },
        {
            "leaves": [
                {
                    "start_date": "2027-02-30",
                    "end_date": "2027-03-02",
                },
            ],
        },
    ]

    for invalid_payload in invalid_payloads:
        invalid_response = await client.put(
            url,
            headers=headers,
            json=invalid_payload,
        )

        assert invalid_response.status_code == 422, invalid_response.text


async def test_doctor_cannot_edit_break_times_or_leaves_and_other_org_isolated(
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

    doctor_id = await create_doctor(
        client,
        owner_a,
        f"protected-doctor-{uuid4().hex}@example.com",
    )

    doctor = await db_session.scalar(
        select(Doctor).where(Doctor.id == doctor_id)
    )
    assert doctor is not None

    doctor_user = await db_session.get(User, doctor.user_id)
    assert doctor_user is not None

    for endpoint, payload in [
        (
            "break-times",
            {
                "break_times": [
                    {
                        "days": ["monday"],
                        "start": "12:00",
                        "end": "13:00",
                    },
                ],
            },
        ),
        ("leaves", {"leaves": []}),
    ]:
        doctor_response = await client.put(
            f"/api/v1/doctors/{doctor_id}/{endpoint}",
            headers=auth_headers(doctor_user),
            json=payload,
        )

        assert doctor_response.status_code == 403

        other_org_response = await client.put(
            f"/api/v1/doctors/{doctor_id}/{endpoint}",
            headers=auth_headers(owner_b),
            json=payload,
        )

        assert other_org_response.status_code == 404


async def test_new_doctor_has_empty_break_times_and_leaves(
    client,
    db_session,
):
    owner = await make_user(db_session, role=UserRole.OWNER)

    doctor_id = await create_doctor(
        client,
        owner,
        f"empty-availability-{uuid4().hex}@example.com",
    )

    response = await client.get(
        f"/api/v1/doctors/{doctor_id}/availability",
        headers=auth_headers(owner),
    )

    assert response.status_code == 200, response.text

    data = response.json()

    assert data["break_times"] == []
    assert data["leaves"] == []

    assert data["working_schedule"] == {
        "monday": [],
        "tuesday": [],
        "wednesday": [],
        "thursday": [],
        "friday": [],
        "saturday": [],
        "sunday": [],
    }
