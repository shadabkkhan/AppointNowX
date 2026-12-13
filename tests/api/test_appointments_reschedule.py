
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.time import get_now
from app.core.tokens import create_access_token
from app.main import app
from app.models.appointment import Appointment, AppointmentStatus
from app.models.doctor import Doctor
from app.models.user import User, UserRole
from tests.factories import TEST_PASSWORD, make_organization, make_user


pytestmark = pytest.mark.anyio

UTC = timezone.utc
FIXED_NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
ORIGINAL_START = "2026-12-14T09:00:00+05:30"
NEW_START = "2026-12-14T09:30:00+05:30"


def auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )
    return {"Authorization": f"Bearer {token}"}


def install_fixed_now(now: datetime = FIXED_NOW) -> None:
    app.dependency_overrides[get_now] = lambda: now


def monday_schedule() -> dict:
    return {
        "monday": [{"start": "09:00", "end": "12:00"}],
    }


async def create_doctor(client, owner: User) -> int:
    response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        json={
            "email": f"{uuid4().hex}@example.com",
            "password": TEST_PASSWORD,
            "name": "Dr Reschedule",
            "speciality": "Dentistry",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def configure_doctor(
    db_session,
    doctor_id: int,
    break_times: list | None = None,
) -> None:
    doctor = await db_session.scalar(
        select(Doctor).where(Doctor.id == doctor_id)
    )
    assert doctor is not None

    doctor.working_schedule = monday_schedule()
    doctor.appointment_duration = {"consultation": 30}
    doctor.break_times = break_times or []
    await db_session.flush()


def appointment_payload(doctor_id: int, start: str) -> dict:
    return {
        "doctor_id": doctor_id,
        "appointment_type": "consultation",
        "start": start,
        "patient": {
            "name": "Reschedule Patient",
            "phone": "9876543210",
        },
    }


async def create_appointment(
    client,
    headers: dict[str, str],
    doctor_id: int,
    start: str = ORIGINAL_START,
) -> dict:
    response = await client.post(
        "/api/v1/appointments",
        headers=headers,
        json=appointment_payload(doctor_id, start),
    )
    assert response.status_code == 201, response.text
    return response.json()


async def reschedule(
    client,
    headers: dict[str, str],
    appointment_id: int,
    new_start: str = NEW_START,
):
    return await client.post(
        f"/api/v1/appointments/{appointment_id}/reschedule",
        headers=headers,
        json={"new_start": new_start},
    )


async def setup_booking(client, db_session):
    install_fixed_now()
    owner = await make_user(db_session, role=UserRole.OWNER)
    headers = auth_headers(owner)
    doctor_id = await create_doctor(client, owner)
    await configure_doctor(db_session, doctor_id)
    created = await create_appointment(
        client, headers, doctor_id
    )
    return owner, headers, doctor_id, created


async def test_reschedule_preserves_duration_and_status(
    client,
    db_session,
):
    _, headers, _, created = await setup_booking(client, db_session)

    response = await reschedule(
        client, headers, created["id"]
    )

    assert response.status_code == 200, response.text
    data = response.json()

    assert data["id"] == created["id"]
    assert data["status"] == "confirmed"
    assert data["start"] == "2026-12-14T04:00:00Z"
    assert data["end"] == "2026-12-14T04:30:00Z"

    appointment = await db_session.get(Appointment, created["id"])
    assert appointment is not None
    assert appointment.status == AppointmentStatus.CONFIRMED
    assert appointment.scheduled_start.replace(tzinfo=UTC) == datetime(
        2026, 12, 14, 4, 0, tzinfo=UTC
    )
    assert (
        appointment.scheduled_end - appointment.scheduled_start
    ).total_seconds() == 1800


async def test_reschedule_excludes_own_appointment_from_overlap_check(
    client,
    db_session,
):
    _, headers, _, created = await setup_booking(client, db_session)

    response = await reschedule(
        client, headers, created["id"], NEW_START
    )

    assert response.status_code == 200, response.text
    assert response.json()["start"] == "2026-12-14T04:00:00Z"


async def test_reschedule_rejects_another_appointment_conflict(
    client,
    db_session,
):
    _, headers, doctor_id, first = await setup_booking(
        client, db_session
    )

    await create_appointment(
        client,
        headers,
        doctor_id,
        NEW_START,
    )

    response = await reschedule(
        client, headers, first["id"], NEW_START
    )

    assert response.status_code == 409

    unchanged = await db_session.get(Appointment, first["id"])
    assert unchanged is not None
    assert unchanged.scheduled_start.replace(tzinfo=UTC) == datetime(
        2026, 12, 14, 3, 30, tzinfo=UTC
    )


async def test_reschedule_rejects_break_time(
    client,
    db_session,
):
    _, headers, doctor_id, created = await setup_booking(
        client, db_session
    )

    await configure_doctor(
        db_session,
        doctor_id,
        break_times=[
            {
                "days": ["monday"],
                "start": "09:30",
                "end": "10:00",
                "label": "Lunch",
            }
        ],
    )

    response = await reschedule(
        client, headers, created["id"], NEW_START
    )

    assert response.status_code == 409


async def test_reschedule_rejects_outside_working_hours(
    client,
    db_session,
):
    _, headers, _, created = await setup_booking(client, db_session)

    response = await reschedule(
        client,
        headers,
        created["id"],
        "2026-12-14T12:00:00+05:30",
    )

    assert response.status_code == 409


async def test_reschedule_rejects_same_time(
    client,
    db_session,
):
    _, headers, _, created = await setup_booking(client, db_session)

    response = await reschedule(
        client,
        headers,
        created["id"],
        ORIGINAL_START,
    )

    assert response.status_code == 409


async def test_cancelled_appointment_cannot_be_rescheduled(
    client,
    db_session,
):
    _, headers, _, created = await setup_booking(client, db_session)

    appointment = await db_session.get(Appointment, created["id"])
    assert appointment is not None
    appointment.status = AppointmentStatus.CANCELLED
    await db_session.flush()

    response = await reschedule(
        client, headers, created["id"]
    )

    assert response.status_code == 409


async def test_started_appointment_cannot_be_rescheduled(
    client,
    db_session,
):
    _, headers, _, created = await setup_booking(client, db_session)

    install_fixed_now(
        datetime(2026, 12, 14, 4, 0, tzinfo=UTC)
    )

    response = await reschedule(
        client, headers, created["id"]
    )

    assert response.status_code == 409


async def test_doctor_cannot_reschedule_appointment(
    client,
    db_session,
):
    _, _, doctor_id, created = await setup_booking(
        client, db_session
    )

    doctor = await db_session.get(Doctor, doctor_id)
    assert doctor is not None
    doctor_user = await db_session.get(User, doctor.user_id)
    assert doctor_user is not None

    response = await reschedule(
        client,
        auth_headers(doctor_user),
        created["id"],
    )

    assert response.status_code == 403


async def test_other_organization_cannot_reschedule_appointment(
    client,
    db_session,
):
    _, _, _, created = await setup_booking(client, db_session)

    other_org = await make_organization(db_session)
    other_owner = await make_user(
        db_session,
        organization=other_org,
        role=UserRole.OWNER,
    )

    response = await reschedule(
        client,
        auth_headers(other_owner),
        created["id"],
    )

    assert response.status_code == 404


async def test_unauthenticated_user_cannot_reschedule(
    client,
    db_session,
):
    _, _, _, created = await setup_booking(client, db_session)

    response = await client.post(
        f"/api/v1/appointments/{created['id']}/reschedule",
        json={"new_start": NEW_START},
    )

    assert response.status_code == 401


async def test_reschedule_rolls_back_when_commit_fails(
    client,
    db_session,
    monkeypatch,
):
    _, headers, _, created = await setup_booking(client, db_session)

    appointment = await db_session.get(Appointment, created["id"])
    assert appointment is not None
    original_start = appointment.scheduled_start

    original_commit = db_session.commit

    async def fail_commit():
        raise RuntimeError("Simulated commit failure")

    monkeypatch.setattr(db_session, "commit", fail_commit)

    with pytest.raises(RuntimeError, match="Simulated commit failure"):
        await reschedule(client, headers, created["id"])

    monkeypatch.setattr(db_session, "commit", original_commit)

    await db_session.refresh(appointment)
    assert appointment.scheduled_start == original_start


async def test_phase_five_booking_reschedule_cancel_rebook_flow(
    client,
    db_session,
):
    _, headers, doctor_id, created = await setup_booking(
        client, db_session
    )

    moved = await reschedule(
        client, headers, created["id"], NEW_START
    )
    assert moved.status_code == 200, moved.text

    cancelled = await client.post(
        f"/api/v1/appointments/{created['id']}/cancel",
        headers=headers,
        json={"reason": "Patient changed plans"},
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"

    replacement = await create_appointment(
        client, headers, doctor_id, ORIGINAL_START
    )
    assert replacement["status"] == "confirmed"
    assert replacement["start"] == created["start"]


async def test_reschedule_rejects_naive_datetime(
    client,
    db_session,
):
    _, headers, _, created = await setup_booking(
        client, db_session
    )

    response = await client.post(
        f"/api/v1/appointments/{created['id']}/reschedule",
        headers=headers,
        json={"new_start": "2026-12-14T09:30:00"},
    )

    assert response.status_code == 422


async def test_reschedule_rejects_past_date(
    client,
    db_session,
):
    _, headers, _, created = await setup_booking(
        client, db_session
    )

    response = await reschedule(
        client,
        headers,
        created["id"],
        "2026-12-11T09:30:00+05:30",
    )

    assert response.status_code == 409