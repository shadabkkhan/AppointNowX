from datetime import date, datetime, timezone, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.tokens import create_access_token
from app.core.time import get_now
from app.main import app
from app.models.appointment import AppointmentStatus
from app.models.doctor import Doctor
from app.models.user import User, UserRole
from app.db.session import get_db
from tests.factories import (
    make_user,
    make_organization,
    make_appointment,
    TEST_PASSWORD,
)

from app.models.organization import Organization

pytestmark = pytest.mark.anyio

UTC = timezone.utc
FIXED_NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
TARGET_DATE = date(2026, 12, 14)


def auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )
    return {"Authorization": f"Bearer {token}"}


async def create_doctor(
    client,
    owner: User,
    email: str | None = None,
) -> int:
    response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        json={
            "email": email or f"{uuid4().hex}@example.com",
            "password": TEST_PASSWORD,
            "name": "Dr Slots",
            "speciality": "Dentistry",
        },
    )

    assert response.status_code == 201, response.text
    return response.json()["id"]


async def configure_doctor(
    db_session,
    doctor_id: int,
    *,
    schedule: dict | None = None,
    durations: dict | None = None,
    active: bool = True,
    on_leave: bool = False,
    leaves: list | None = None,
    max_patient_per_day: int | None = None,
) -> Doctor:
    doctor = await db_session.scalar(
        select(Doctor).where(Doctor.id == doctor_id)
    )
    assert doctor is not None

    user = await db_session.get(
        User,
        doctor.user_id,
    )
    assert user is not None

    user.is_active = active
    doctor.working_schedule = schedule or {}
    doctor.appointment_duration = durations or {}
    doctor.on_leave = on_leave
    doctor.leaves = leaves
    doctor.max_patient_per_day = max_patient_per_day

    await db_session.flush()
    return doctor


def monday_schedule() -> dict:
    return {
        "monday": [
            {"start": "09:00", "end": "12:00"},
        ],
    }


def install_fixed_now() -> None:
    app.dependency_overrides[get_now] = lambda: FIXED_NOW


async def test_get_slots_returns_available_slots(
    client,
    db_session,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)

    await configure_doctor(
        db_session,
        doctor_id,
        schedule=monday_schedule(),
        durations={"consultation": 30},
    )

    response = await client.get(
        f"/api/v1/doctors/{doctor_id}/slots",
        headers=auth_headers(owner),
        params={
            "date": "2026-12-14",
            "appointment_type": "consultation",
        },
    )

    assert response.status_code == 200, response.text

    data = response.json()
    assert data["doctor_id"] == doctor_id
    assert data["date"] == "2026-12-14"
    assert data["timezone"] == "Asia/Kolkata"
    assert data["appointment_type"] == "consultation"
    assert data["duration_minutes"] == 30
    assert len(data["slots"]) == 11
    assert data["slots"][0] == "2026-12-14T09:00:00+05:30"
    assert data["blocked_reason"] is None




async def test_booking_statuses_block_slots_except_cancelled(
    client,
    db_session,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)

    doctor = await configure_doctor(
        db_session,
        doctor_id,
        schedule=monday_schedule(),
        durations={"consultation": 30},
    )

    organization = await db_session.get(
        Organization,
        owner.organization_id,
    )
    assert organization is not None

    appointments = [
        (datetime(2026, 12, 14, 3, 30, tzinfo=UTC),
        AppointmentStatus.CONFIRMED, "Confirmed Patient"),
        (datetime(2026, 12, 14, 4, 30, tzinfo=UTC),
        AppointmentStatus.PENDING, "Pending Patient"),
        (datetime(2026, 12, 14, 5, 30, tzinfo=UTC),
        AppointmentStatus.CANCELLED, "Cancelled Patient"),
    ]

    for start, status, patient_name in appointments:
        await make_appointment(
            db_session,
            organization=organization,
            doctor=doctor,
            patient_name=patient_name,
            patient_phone="9876543210",
            appointment_type="consultation",
            scheduled_start=start,
            scheduled_end=start + timedelta(minutes=30),
            timezone="Asia/Kolkata",
            status=status,
        )

    response = await client.get(
        f"/api/v1/doctors/{doctor_id}/slots",
        headers=auth_headers(owner),
        params={
            "date": "2026-12-14",
            "appointment_type": "consultation",
        },
    )

    assert response.status_code == 200, response.text

    slots = response.json()["slots"]

    assert "2026-12-14T09:00:00+05:30" not in slots
    assert "2026-12-14T09:15:00+05:30" not in slots

    assert "2026-12-14T10:00:00+05:30" not in slots
    assert "2026-12-14T10:15:00+05:30" not in slots

    assert "2026-12-14T11:00:00+05:30" in slots



async def test_utc_booking_blocks_correct_ist_slot(
    client,
    db_session,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)

    doctor = await configure_doctor(
        db_session,
        doctor_id,
        schedule=monday_schedule(),
        durations={"consultation": 30},
    )

    from app.models.organization import Organization

    organization = await db_session.get(
        Organization,
        owner.organization_id,
    )
    assert organization is not None

    await make_appointment(
        db_session,
        organization=organization,
        doctor=doctor,
        patient_name="UTC Patient",
        patient_phone="9876543210",
        appointment_type="consultation",
        scheduled_start=datetime(
            2026, 12, 14, 3, 30, tzinfo=UTC
        ),
        scheduled_end=datetime(
            2026, 12, 14, 4, 0, tzinfo=UTC
        ),
        timezone="Asia/Kolkata",
        status=AppointmentStatus.CONFIRMED,
    )

    response = await client.get(
        f"/api/v1/doctors/{doctor_id}/slots",
        headers=auth_headers(owner),
        params={
            "date": "2026-12-14",
            "appointment_type": "consultation",
        },
    )

    assert response.status_code == 200, response.text

    slots = response.json()["slots"]
    assert "2026-12-14T09:00:00+05:30" not in slots
    assert "2026-12-14T09:30:00+05:30" in slots


@pytest.mark.parametrize(
    "configuration,requested_date",
    [
        (
            {"active": False},
            "2026-12-14",
        ),
        (
            {
                "leaves": [
                    {
                        "start_date": "2026-12-14",
                        "end_date": "2026-12-14",
                    }
                ],
            },
            "2026-12-14",
        ),
        (
            {"schedule": monday_schedule()},
            "2026-12-15",
        ),
    ],
)
async def test_blocked_days_return_no_slots(
    client,
    db_session,
    configuration,
    requested_date,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)

    defaults = {
        "schedule": monday_schedule(),
        "durations": {"consultation": 30},
    }
    defaults.update(configuration)

    await configure_doctor(
        db_session,
        doctor_id,
        **defaults,
    )

    response = await client.get(
        f"/api/v1/doctors/{doctor_id}/slots",
        headers=auth_headers(owner),
        params={
            "date": requested_date,
            "appointment_type": "consultation",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["slots"] == []
    assert response.json()["blocked_reason"] is not None


async def test_slot_validation_errors(
    client,
    db_session,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)

    await configure_doctor(
        db_session,
        doctor_id,
        schedule=monday_schedule(),
        durations={"consultation": 30},
    )

    url = f"/api/v1/doctors/{doctor_id}/slots"
    headers = auth_headers(owner)

    unknown_type = await client.get(
        url,
        headers=headers,
        params={
            "date": "2026-12-14",
            "appointment_type": "cleaning",
        },
    )
    assert unknown_type.status_code == 422

    past_date = await client.get(
        url,
        headers=headers,
        params={
            "date": "2026-12-11",
            "appointment_type": "consultation",
        },
    )
    assert past_date.status_code == 422

    too_far = await client.get(
        url,
        headers=headers,
        params={
            "date": "2027-02-11",
            "appointment_type": "consultation",
        },
    )
    assert too_far.status_code == 422

    await configure_doctor(
        db_session,
        doctor_id,
        schedule=monday_schedule(),
        durations={},
    )

    no_types = await client.get(
        url,
        headers=headers,
        params={
            "date": "2026-12-14",
            "appointment_type": "consultation",
        },
    )
    assert no_types.status_code == 409


async def test_slot_access_control(
    client,
    db_session,
):
    install_fixed_now()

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

    doctor_id = await create_doctor(client, owner_a)

    await configure_doctor(
        db_session,
        doctor_id,
        schedule=monday_schedule(),
        durations={"consultation": 30},
    )

    doctor_user = await db_session.scalar(
        select(User).where(
            User.organization_id == organization_a.id,
            User.role == UserRole.DOCTOR,
        )
    )
    assert doctor_user is not None

    url = f"/api/v1/doctors/{doctor_id}/slots"
    params = {
        "date": "2026-12-14",
        "appointment_type": "consultation",
    }

    own_response = await client.get(
        url,
        headers=auth_headers(doctor_user),
        params=params,
    )
    assert own_response.status_code == 200

    colleague_id = await create_doctor(client, owner_a)

    colleague_response = await client.get(
        f"/api/v1/doctors/{colleague_id}/slots",
        headers=auth_headers(doctor_user),
        params=params,
    )
    assert colleague_response.status_code == 403

    other_org_response = await client.get(
        url,
        headers=auth_headers(owner_b),
        params=params,
    )
    assert other_org_response.status_code == 404

    unauthenticated = await client.get(
        url,
        params=params,
    )
    assert unauthenticated.status_code == 401
