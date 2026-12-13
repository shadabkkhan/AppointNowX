
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.exceptions import InvalidStatusTransitionError
from app.core.time import get_now
from app.core.tokens import create_access_token
from app.main import app
from app.models.appointment import Appointment, AppointmentStatus
from app.models.doctor import Doctor
from app.models.organization import Organization
from app.models.user import User, UserRole
from app.services.appointment_service import assert_transition_allowed
from tests.factories import TEST_PASSWORD, make_organization, make_user


pytestmark = pytest.mark.anyio

UTC = timezone.utc
FIXED_NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
APPOINTMENT_START = "2026-12-14T09:00:00+05:30"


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
) -> Doctor:
    doctor = await db_session.scalar(
        select(Doctor).where(Doctor.id == doctor_id)
    )
    assert doctor is not None

    doctor.working_schedule = monday_schedule()
    doctor.appointment_duration = {"consultation": 30}
    doctor.break_times = []

    await db_session.flush()
    return doctor


def appointment_payload(
    doctor_id: int,
    start: str = APPOINTMENT_START,
) -> dict:
    return {
        "doctor_id": doctor_id,
        "appointment_type": "consultation",
        "start": start,
        "patient": {
            "name": "Test Patient",
            "phone": "9876543210",
        },
        "notes": "Routine dental consultation",
    }


async def create_appointment(
    client,
    owner: User,
    doctor_id: int,
    start: str = APPOINTMENT_START,
    headers: dict[str, str] | None = None,
) -> dict:
    response = await client.post(
        "/api/v1/appointments",
        headers=headers or auth_headers(owner),
        json=appointment_payload(doctor_id, start),
    )

    assert response.status_code == 201, response.text
    return response.json()


async def get_doctor_user(
    db_session,
    doctor_id: int,
) -> User:
    doctor = await db_session.get(Doctor, doctor_id)
    assert doctor is not None

    user = await db_session.get(User, doctor.user_id)
    assert user is not None
    return user


@pytest.mark.parametrize(
    "current,target,now",
    [
        (
            AppointmentStatus.PENDING,
            AppointmentStatus.CONFIRMED,
            FIXED_NOW,
        ),
        (
            AppointmentStatus.PENDING,
            AppointmentStatus.CANCELLED,
            FIXED_NOW,
        ),
        (
            AppointmentStatus.CONFIRMED,
            AppointmentStatus.COMPLETED,
            datetime(2026, 12, 14, 3, 31, tzinfo=UTC),
        ),
        (
            AppointmentStatus.CONFIRMED,
            AppointmentStatus.NO_SHOW,
            datetime(2026, 12, 14, 3, 31, tzinfo=UTC),
        ),
        (
            AppointmentStatus.CONFIRMED,
            AppointmentStatus.CANCELLED,
            FIXED_NOW,
        ),
    ],
)
def test_allowed_status_transitions(current, target, now):
    scheduled_start = datetime(2026, 12, 14, 3, 30, tzinfo=UTC)

    assert_transition_allowed(
        current_status=current,
        target_status=target,
        scheduled_start=scheduled_start,
        now=now,
    )


@pytest.mark.parametrize(
    "current,target",
    [
        (AppointmentStatus.PENDING, AppointmentStatus.COMPLETED),
        (AppointmentStatus.PENDING, AppointmentStatus.NO_SHOW),
        (AppointmentStatus.COMPLETED, AppointmentStatus.CONFIRMED),
        (AppointmentStatus.CANCELLED, AppointmentStatus.CONFIRMED),
        (AppointmentStatus.NO_SHOW, AppointmentStatus.CONFIRMED),
    ],
)
def test_forbidden_status_transitions(current, target):
    scheduled_start = datetime(2026, 12, 14, 3, 30, tzinfo=UTC)

    with pytest.raises(InvalidStatusTransitionError):
        assert_transition_allowed(
            current_status=current,
            target_status=target,
            scheduled_start=scheduled_start,
            now=FIXED_NOW,
        )


def test_cannot_cancel_after_appointment_start():
    scheduled_start = datetime(2026, 12, 14, 3, 30, tzinfo=UTC)
    now = datetime(2026, 12, 14, 3, 31, tzinfo=UTC)

    with pytest.raises(InvalidStatusTransitionError):
        assert_transition_allowed(
            current_status=AppointmentStatus.CONFIRMED,
            target_status=AppointmentStatus.CANCELLED,
            scheduled_start=scheduled_start,
            now=now,
        )


def test_cannot_complete_before_appointment_start():
    scheduled_start = datetime(2026, 12, 14, 3, 30, tzinfo=UTC)

    with pytest.raises(InvalidStatusTransitionError):
        assert_transition_allowed(
            current_status=AppointmentStatus.CONFIRMED,
            target_status=AppointmentStatus.COMPLETED,
            scheduled_start=scheduled_start,
            now=FIXED_NOW,
        )



async def test_cancel_appointment_and_reuse_its_slot(
    client,
    db_session,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)
    await configure_doctor(db_session, doctor_id)

    headers = auth_headers(owner)

    created = await create_appointment(
        client,
        owner,
        doctor_id,
        headers=headers,
    )

    appointment_id = created["id"]

    cancelled = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel",
        headers=headers,
        json={"reason": "Patient requested cancellation"},
    )

    assert cancelled.status_code == 200, cancelled.text

    data = cancelled.json()
    assert data["id"] == appointment_id
    assert data["status"] == "cancelled"
    assert data["cancellation_reason"] == "Patient requested cancellation"

    appointment = await db_session.get(Appointment, appointment_id)
    assert appointment is not None
    assert appointment.status == AppointmentStatus.CANCELLED
    assert appointment.cancellation_reason == "Patient requested cancellation"

    repeated_cancel = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel",
        headers=headers,
    )

    assert repeated_cancel.status_code == 409

    replacement = await create_appointment(
        client,
        owner,
        doctor_id,
        headers=headers,
    )

    assert replacement["status"] == "confirmed"
    assert replacement["start"] == created["start"]


async def test_cancel_appointment_without_request_body(
    client,
    db_session,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)
    await configure_doctor(db_session, doctor_id)

    created = await create_appointment(client, owner, doctor_id)

    response = await client.post(
        f"/api/v1/appointments/{created['id']}/cancel",
        headers=auth_headers(owner),
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"
    assert response.json()["cancellation_reason"] is None


# 3. Status update endpoint


async def test_confirmed_appointment_can_be_completed_after_start(
    client,
    db_session,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)
    await configure_doctor(db_session, doctor_id)

    created = await create_appointment(client, owner, doctor_id)

    after_start = datetime(2026, 12, 14, 3, 31, tzinfo=UTC)
    install_fixed_now(after_start)

    response = await client.post(
        f"/api/v1/appointments/{created['id']}/status",
        headers=auth_headers(owner),
        json={"status": "completed"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"

    appointment = await db_session.get(Appointment, created["id"])
    assert appointment is not None
    assert appointment.status == AppointmentStatus.COMPLETED


async def test_completed_appointment_cannot_be_confirmed_again(
    client,
    db_session,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)
    await configure_doctor(db_session, doctor_id)

    created = await create_appointment(client, owner, doctor_id)

    after_start = datetime(2026, 12, 14, 3, 31, tzinfo=UTC)
    install_fixed_now(after_start)

    completed = await client.post(
        f"/api/v1/appointments/{created['id']}/status",
        headers=auth_headers(owner),
        json={"status": "completed"},
    )
    assert completed.status_code == 200, completed.text

    repeated = await client.post(
        f"/api/v1/appointments/{created['id']}/status",
        headers=auth_headers(owner),
        json={"status": "confirmed"},
    )

    assert repeated.status_code == 422 or repeated.status_code == 409


async def test_future_appointment_cannot_be_completed(
    client,
    db_session,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)
    await configure_doctor(db_session, doctor_id)

    created = await create_appointment(client, owner, doctor_id)

    response = await client.post(
        f"/api/v1/appointments/{created['id']}/status",
        headers=auth_headers(owner),
        json={"status": "completed"},
    )

    assert response.status_code == 409


# 4. Role permissions and doctor appointment access


async def test_doctor_can_view_own_appointment_but_not_colleagues(
    client,
    db_session,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)

    doctor_a_id = await create_doctor(client, owner)
    doctor_b_id = await create_doctor(client, owner)

    await configure_doctor(db_session, doctor_a_id)
    await configure_doctor(db_session, doctor_b_id)

    appointment_a = await create_appointment(
        client,
        owner,
        doctor_a_id,
    )
    appointment_b = await create_appointment(
        client,
        owner,
        doctor_b_id,
    )

    doctor_a_user = await get_doctor_user(db_session, doctor_a_id)
    headers = auth_headers(doctor_a_user)

    own_appointment = await client.get(
        f"/api/v1/appointments/{appointment_a['id']}",
        headers=headers,
    )

    assert own_appointment.status_code == 200, own_appointment.text

    colleague_appointment = await client.get(
        f"/api/v1/appointments/{appointment_b['id']}",
        headers=headers,
    )

    assert colleague_appointment.status_code == 403


async def test_doctor_cannot_cancel_or_change_appointment_status(
    client,
    db_session,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)
    await configure_doctor(db_session, doctor_id)

    created = await create_appointment(client, owner, doctor_id)
    doctor_user = await get_doctor_user(db_session, doctor_id)

    headers = auth_headers(doctor_user)
    appointment_id = created["id"]

    cancel_response = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel",
        headers=headers,
    )

    status_response = await client.post(
        f"/api/v1/appointments/{appointment_id}/status",
        headers=headers,
        json={"status": "confirmed"},
    )

    assert cancel_response.status_code == 403
    assert status_response.status_code == 403


async def test_unauthenticated_user_cannot_access_appointment_status_actions(
    client,
    db_session,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)
    await configure_doctor(db_session, doctor_id)

    created = await create_appointment(client, owner, doctor_id)
    appointment_id = created["id"]

    cancel_response = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel",
    )

    status_response = await client.post(
        f"/api/v1/appointments/{appointment_id}/status",
        json={"status": "confirmed"},
    )

    assert cancel_response.status_code == 401
    assert status_response.status_code == 401


# 5. Organization isolation


@pytest.mark.parametrize(
    "action",
    ["get", "cancel", "status"],
)
async def test_other_organization_cannot_access_appointment(
    client,
    db_session,
    action,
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
    await configure_doctor(db_session, doctor_id)

    created = await create_appointment(client, owner_a, doctor_id)

    headers_b = auth_headers(owner_b)
    appointment_id = created["id"]

    if action == "get":
        response = await client.get(
            f"/api/v1/appointments/{appointment_id}",
            headers=headers_b,
        )
    elif action == "cancel":
        response = await client.post(
            f"/api/v1/appointments/{appointment_id}/cancel",
            headers=headers_b,
        )
    else:
        response = await client.post(
            f"/api/v1/appointments/{appointment_id}/status",
            headers=headers_b,
            json={"status": "confirmed"},
        )

    assert response.status_code == 404


# 6. Request validation


@pytest.mark.parametrize(
    "payload",
    [
        {"status": "cancelled"},
        {"status": "pending"},
        {"status": "invalid"},
        {"status": "confirmed", "organization_id": 999},
        {"status": "confirmed", "doctor_id": 999},
    ],
)
async def test_status_endpoint_rejects_invalid_or_extra_fields(
    client,
    db_session,
    payload,
):
    install_fixed_now()

    owner = await make_user(db_session, role=UserRole.OWNER)
    doctor_id = await create_doctor(client, owner)
    await configure_doctor(db_session, doctor_id)

    created = await create_appointment(client, owner, doctor_id)

    response = await client.post(
        f"/api/v1/appointments/{created['id']}/status",
        headers=auth_headers(owner),
        json=payload,
    )

    assert response.status_code == 422
