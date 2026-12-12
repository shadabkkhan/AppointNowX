
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.tokens import create_access_token
from app.core.time import get_now
from app.main import app
from app.models.appointment import Appointment, AppointmentStatus
from app.models.doctor import Doctor
from app.models.organization import Organization
from app.models.user import User, UserRole
from tests.factories import (
    TEST_PASSWORD,
    make_organization,
    make_user,
)


pytestmark = pytest.mark.anyio

UTC = timezone.utc
FIXED_NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


def auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )
    return {"Authorization": f"Bearer {token}"}


def install_fixed_now() -> None:
    app.dependency_overrides[get_now] = lambda: FIXED_NOW


def monday_schedule() -> dict:
    return {
        "monday": [
            {"start": "09:00", "end": "12:00"},
        ],
    }


async def create_doctor(client, owner: User) -> int:
    response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        json={
            "email": f"{uuid4().hex}@example.com",
            "password": TEST_PASSWORD,
            "name": "Dr Appointment",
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
    break_times: list | None = None,
    amount: Decimal = Decimal("750.00"),
    currency: str = "INR",
) -> Doctor:
    doctor = await db_session.scalar(
        select(Doctor).where(Doctor.id == doctor_id)
    )
    assert doctor is not None

    doctor.working_schedule = schedule or {}
    doctor.appointment_duration = durations or {}
    doctor.break_times = break_times or []
    doctor.amount = amount
    doctor.currency = currency

    await db_session.flush()
    return doctor


def appointment_payload(
    *,
    doctor_id: int,
    start: str = "2026-12-14T09:00:00+05:30",
    appointment_type: str = "consultation",
) -> dict:
    return {
        "doctor_id": doctor_id,
        "appointment_type": appointment_type,
        "start": start,
        "patient": {
            "name": "Test Patient",
            "phone": "9876543210",
        },
        "notes": "Routine dental consultation",
    }


async def post_appointment(
    client,
    headers: dict[str, str],
    payload: dict,
):
    return await client.post(
        "/api/v1/appointments",
        headers=headers,
        json=payload,
    )


@pytest.mark.parametrize("role", [UserRole.OWNER, UserRole.ADMIN])
async def test_owner_and_admin_can_create_appointment(
    client,
    db_session,
    role,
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

    editor = owner
    if role == UserRole.ADMIN:
        organization = await db_session.get(
            Organization,
            owner.organization_id,
        )
        assert organization is not None

        editor = await make_user(
            db_session,
            organization=organization,
            role=UserRole.ADMIN,
        )

    headers = auth_headers(editor)

    response = await post_appointment(
        client,
        headers,
        appointment_payload(doctor_id=doctor_id),
    )

    assert response.status_code == 201, response.text

    data = response.json()
    assert data["doctor_id"] == doctor_id
    assert data["appointment_type"] == "consultation"
    assert data["start"] == "2026-12-14T03:30:00Z"
    assert data["end"] == "2026-12-14T04:00:00Z"
    assert data["status"] == "confirmed"
    assert Decimal(data["amount"]) == Decimal("750.00")
    assert data["currency"] == "INR"
    assert data["patient_name"] == "Test Patient"
    assert data["patient_phone"] == "9876543210"

    appointment = await db_session.scalar(
        select(Appointment).where(Appointment.id == data["id"])
    )
    assert appointment is not None
    assert appointment.organization_id == owner.organization_id
    assert appointment.doctor_id == doctor.id
    assert appointment.scheduled_start.replace(tzinfo=UTC) == datetime(
        2026, 12, 14, 3, 30, tzinfo=UTC
    )
    assert appointment.scheduled_end.replace(tzinfo=UTC) == datetime(
        2026, 12, 14, 4, 0, tzinfo=UTC
    )
    assert appointment.status == AppointmentStatus.CONFIRMED


async def test_doctor_and_unauthenticated_user_cannot_create_appointment(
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

    doctor_user = await db_session.scalar(
        select(User).where(
            User.organization_id == owner.organization_id,
            User.role == UserRole.DOCTOR,
        )
    )
    assert doctor_user is not None

    doctor_headers = auth_headers(doctor_user)
    payload = appointment_payload(doctor_id=doctor_id)

    forbidden = await client.post(
        "/api/v1/appointments",
        headers=doctor_headers,
        json=payload,
    )
    assert forbidden.status_code == 403

    unauthenticated = await client.post(
        "/api/v1/appointments",
        json=payload,
    )
    assert unauthenticated.status_code == 401


async def test_double_booking_overlap_and_back_to_back_booking(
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

    headers = auth_headers(owner)

    first = await post_appointment(
        client,
        headers,
        appointment_payload(doctor_id=doctor_id),
    )
    assert first.status_code == 201, first.text

    duplicate = await post_appointment(
        client,
        headers,
        appointment_payload(doctor_id=doctor_id),
    )
    assert duplicate.status_code == 409

    overlapping = await post_appointment(
        client,
        headers,
        appointment_payload(
            doctor_id=doctor_id,
            start="2026-12-14T09:15:00+05:30",
        ),
    )
    assert overlapping.status_code == 409

    back_to_back = await post_appointment(
        client,
        headers,
        appointment_payload(
            doctor_id=doctor_id,
            start="2026-12-14T09:30:00+05:30",
        ),
    )
    assert back_to_back.status_code == 201, back_to_back.text


async def test_cancelled_appointment_frees_its_slot(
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

    headers = auth_headers(owner)

    first = await post_appointment(
        client,
        headers,
        appointment_payload(doctor_id=doctor_id),
    )
    assert first.status_code == 201, first.text

    appointment = await db_session.scalar(
        select(Appointment).where(
            Appointment.id == first.json()["id"]
        )
    )
    assert appointment is not None

    appointment.status = AppointmentStatus.CANCELLED
    await db_session.flush()

    second = await post_appointment(
        client,
        headers,
        appointment_payload(doctor_id=doctor_id),
    )
    assert second.status_code == 201, second.text


@pytest.mark.parametrize(
    "start,break_times,expected_status",
    [
        (
            "2026-12-14T09:07:00+05:30",
            [],
            409,
        ),
        (
            "2026-12-14T09:30:00+05:30",
            [
                {
                    "days": ["monday"],
                    "start": "09:30",
                    "end": "10:00",
                    "label": "Break",
                }
            ],
            409,
        ),
        (
            "2026-12-14T12:00:00+05:30",
            [],
            409,
        ),
        (
            "2026-12-11T09:00:00+05:30",
            [],
            422,
        ),
        (
            "2026-12-14T09:00:00",
            [],
            422,
        ),
    ],
)
async def test_invalid_or_unavailable_start_is_rejected(
    client,
    db_session,
    start,
    break_times,
    expected_status,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)

    await configure_doctor(
        db_session,
        doctor_id,
        schedule=monday_schedule(),
        durations={"consultation": 30},
        break_times=break_times,
    )

    headers = auth_headers(owner)

    response = await post_appointment(
        client,
        headers,
        appointment_payload(
            doctor_id=doctor_id,
            start=start,
        ),
    )

    assert response.status_code == expected_status, response.text


async def test_unknown_type_and_other_organization_doctor_are_rejected(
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

    doctor_a = await create_doctor(client, owner_a)
    doctor_b = await create_doctor(client, owner_b)

    await configure_doctor(
        db_session,
        doctor_a,
        schedule=monday_schedule(),
        durations={"consultation": 30},
    )
    await configure_doctor(
        db_session,
        doctor_b,
        schedule=monday_schedule(),
        durations={"consultation": 30},
    )

    headers_a = auth_headers(owner_a)

    unknown_type = await post_appointment(
        client,
        headers_a,
        appointment_payload(
            doctor_id=doctor_a,
            appointment_type="cleaning",
        ),
    )
    assert unknown_type.status_code == 422

    other_org_doctor = await post_appointment(
        client,
        headers_a,
        appointment_payload(doctor_id=doctor_b),
    )
    assert other_org_doctor.status_code == 404


@pytest.mark.parametrize(
    "extra_field,extra_value",
    [
        ("organization_id", 999),
        ("status", "confirmed"),
        ("amount", "1.00"),
        ("end", "2026-12-14T10:00:00+05:30"),
    ],
)
async def test_client_cannot_supply_server_controlled_fields(
    client,
    db_session,
    extra_field,
    extra_value,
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

    headers = auth_headers(owner)

    payload = appointment_payload(doctor_id=doctor_id)
    payload[extra_field] = extra_value

    response = await post_appointment(client, headers, payload)

    assert response.status_code == 422, response.text
