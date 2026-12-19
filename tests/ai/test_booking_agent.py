
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.ai.booking_agent import (
    LLMTurn,
    SAFE_FALLBACK_MESSAGE,
    ToolCall,
    run_booking_agent,
)
from app.ai.tool_executor import MAX_TOOL_CALLS, ToolExecutor
from app.core.tokens import create_access_token
from app.models.appointment import Appointment
from app.models.doctor import Doctor
from app.models.organization import Organization
from app.models.user import User, UserRole
from tests.factories import TEST_PASSWORD, make_user


pytestmark = pytest.mark.anyio

UTC = timezone.utc
FIXED_NOW = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)
BOOKING_DATE = "2026-12-21"
BOOKING_START = "2026-12-21T09:00:00+05:30"


class FakeLLM:
    """Return predefined model turns without making Gemini API calls."""

    def __init__(self, turns: list[LLMTurn]) -> None:
        self.turns = turns
        self.calls: list[dict] = []

    async def generate_with_tools(
        self,
        system: str,
        messages: list[dict],
        declarations: list,
    ) -> LLMTurn:
        self.calls.append(
            {
                "system": system,
                "messages": list(messages),
                "declarations": declarations,
            }
        )

        if not self.turns:
            raise AssertionError("FakeLLM received an unexpected call.")

        return self.turns.pop(0)


class FakeExecutor:
    """Record tool calls for agent orchestration tests."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def execute(
        self,
        tool_name: str,
        arguments: dict,
    ) -> dict:
        self.calls.append((tool_name, arguments))
        return {"ok": True}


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
    *,
    name: str = "Dr Booking Test",
) -> int:
    response = await client.post(
        "/api/v1/doctors",
        headers=auth_headers(owner),
        json={
            "email": f"{uuid4().hex}@example.com",
            "password": TEST_PASSWORD,
            "name": name,
            "speciality": "Dentistry",
        },
    )

    assert response.status_code == 201, response.text
    doctor_id = response.json()["id"]

    return doctor_id


async def configure_doctor(
    db_session,
    doctor_id: int,
) -> Doctor:
    doctor = await db_session.scalar(
        select(Doctor).where(Doctor.id == doctor_id)
    )
    assert doctor is not None

    doctor.working_schedule = {
        "monday": [
            {"start": "09:00", "end": "12:00"},
        ],
    }
    doctor.appointment_duration = {
        "consultation": 30,
    }
    doctor.break_times = []
    doctor.amount = Decimal("750.00")
    doctor.currency = "INR"

    await db_session.flush()
    return doctor


def model_tool_turn(
    name: str,
    arguments: dict,
    *,
    call_id: str = "call-1",
) -> LLMTurn:
    return LLMTurn(
        text=None,
        tool_calls=[
            ToolCall(
                id=call_id,
                name=name,
                arguments=arguments,
            )
        ],
        assistant_message={
            "role": "model",
            "parts": [
                {
                    "function_call": {
                        "id": call_id,
                        "name": name,
                        "args": arguments,
                    }
                }
            ],
        },
    )


def model_text_turn(text: str) -> LLMTurn:
    return LLMTurn(
        text=text,
        tool_calls=[],
    )


async def test_agent_completes_doctor_listing_slot_search_and_booking(
    client,
    db_session,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    doctor_id = await create_doctor(client, owner)
    await configure_doctor(db_session, doctor_id)

    executor = ToolExecutor(
        session=db_session,
        organization_id=owner.organization_id,
        now=FIXED_NOW,
    )

    llm = FakeLLM(
        [
            model_tool_turn(
                "list_doctors",
                {"speciality": "Dentistry"},
                call_id="list-1",
            ),
            model_tool_turn(
                "find_available_slots",
                {
                    "doctor_id": doctor_id,
                    "date": BOOKING_DATE,
                    "appointment_type": "consultation",
                },
                call_id="slots-1",
            ),
            model_tool_turn(
                "book_appointment",
                {
                    "doctor_id": doctor_id,
                    "appointment_type": "consultation",
                    "start": BOOKING_START,
                    "patient_name": "Test Patient",
                    "patient_phone": "9876543210",
                },
                call_id="book-1",
            ),
            model_text_turn(
                "Your appointment has been booked successfully."
            ),
        ]
    )

    result = await run_booking_agent(
        llm=llm,
        executor=executor,
        messages=[
            {
                "role": "user",
                "parts": [{"text": "I need a consultation."}],
            }
        ],
        today=FIXED_NOW.date(),
        clinic_timezone="Asia/Kolkata",
    )

    assert result == "Your appointment has been booked successfully."
    assert len(llm.calls) == 4

    appointment_count = await db_session.scalar(
        select(func.count())
        .select_from(Appointment)
        .where(
            Appointment.organization_id == owner.organization_id,
            Appointment.doctor_id == doctor_id,
        )
    )

    assert appointment_count == 1

    appointment = await db_session.scalar(
        select(Appointment).where(
            Appointment.organization_id == owner.organization_id,
            Appointment.doctor_id == doctor_id,
        )
    )

    assert appointment is not None
    assert appointment.patient_name == "Test Patient"
    assert appointment.patient_phone == "9876543210"


async def test_executor_rejects_doctor_from_another_organization(
    db_session,
):
    organization_a_owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )
    organization_b = Organization(
        name="Other Clinic",
        type=organization_a_owner.organization.type,
        timezone="Asia/Kolkata",
    )
    db_session.add(organization_b)
    await db_session.flush()

    organization_b_owner = await make_user(
        db_session,
        organization=organization_b,
        role=UserRole.OWNER,
    )

    executor = ToolExecutor(
        session=db_session,
        organization_id=organization_a_owner.organization_id,
        now=FIXED_NOW,
    )

    result = await executor.execute(
        "find_available_slots",
        {
            "doctor_id": 999999,
            "date": BOOKING_DATE,
            "appointment_type": "consultation",
        },
    )

    assert result == {
        "ok": False,
        "error": "doctor_not_found",
    }


async def test_executor_rejects_model_supplied_organization_id(
    db_session,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    executor = ToolExecutor(
        session=db_session,
        organization_id=owner.organization_id,
        now=FIXED_NOW,
    )

    result = await executor.execute(
        "list_doctors",
        {
            "speciality": "Dentistry",
            "organization_id": 999999,
        },
    )

    assert result["ok"] is False
    assert result["error"] == "invalid_arguments"
    assert "organization_id" in result["fields"]


async def test_second_executor_cannot_double_book_an_occupied_slot(
    client,
    db_session,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    doctor_id = await create_doctor(client, owner)
    await configure_doctor(db_session, doctor_id)

    booking_arguments = {
        "doctor_id": doctor_id,
        "appointment_type": "consultation",
        "start": BOOKING_START,
        "patient_name": "Test Patient",
        "patient_phone": "9876543210",
    }

    first_executor = ToolExecutor(
        session=db_session,
        organization_id=owner.organization_id,
        now=FIXED_NOW,
    )

    first_result = await first_executor.execute(
        "book_appointment",
        booking_arguments,
    )

    assert first_result["ok"] is True

    second_executor = ToolExecutor(
        session=db_session,
        organization_id=owner.organization_id,
        now=FIXED_NOW,
    )

    second_result = await second_executor.execute(
        "book_appointment",
        booking_arguments,
    )

    assert second_result == {
        "ok": False,
        "error": "slot_not_available",
    }


async def test_executor_allows_only_one_successful_booking_per_instance(
    client,
    db_session,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    doctor_id = await create_doctor(client, owner)
    await configure_doctor(db_session, doctor_id)

    executor = ToolExecutor(
        session=db_session,
        organization_id=owner.organization_id,
        now=FIXED_NOW,
    )

    arguments = {
        "doctor_id": doctor_id,
        "appointment_type": "consultation",
        "start": BOOKING_START,
        "patient_name": "Test Patient",
        "patient_phone": "9876543210",
    }

    first_result = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert first_result["ok"] is True

    second_result = await executor.execute(
        "book_appointment",
        {
            **arguments,
            "start": "2026-12-21T09:30:00+05:30",
        },
    )

    assert second_result == {
        "ok": False,
        "error": "booking_already_completed",
    }


async def test_executor_enforces_maximum_tool_calls(
    db_session,
):
    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    executor = ToolExecutor(
        session=db_session,
        organization_id=owner.organization_id,
        now=FIXED_NOW,
    )

    for _ in range(MAX_TOOL_CALLS):
        result = await executor.execute(
            "unknown_tool",
            {},
        )
        assert result["error"] == "unknown_tool"

    result = await executor.execute(
        "list_doctors",
        {},
    )

    assert result == {
        "ok": False,
        "error": "tool_limit_reached",
    }


async def test_agent_returns_fallback_when_assistant_message_is_missing():
    llm = FakeLLM(
        [
            LLMTurn(
                text=None,
                tool_calls=[
                    ToolCall(
                        id="call-1",
                        name="list_doctors",
                        arguments={},
                    )
                ],
                assistant_message=None,
            )
        ]
    )

    executor = FakeExecutor()

    result = await run_booking_agent(
        llm=llm,
        executor=executor,
        messages=[
            {
                "role": "user",
                "parts": [{"text": "Find a doctor."}],
            }
        ],
        today=FIXED_NOW.date(),
        clinic_timezone="Asia/Kolkata",
    )

    assert result == SAFE_FALLBACK_MESSAGE
    assert executor.calls == []


async def test_agent_returns_fallback_when_model_returns_empty_text():
    llm = FakeLLM(
        [
            LLMTurn(
                text="   ",
                tool_calls=[],
            )
        ]
    )

    result = await run_booking_agent(
        llm=llm,
        executor=FakeExecutor(),
        messages=[
            {
                "role": "user",
                "parts": [{"text": "Hello."}],
            }
        ],
        today=FIXED_NOW.date(),
        clinic_timezone="Asia/Kolkata",
    )

    assert result == SAFE_FALLBACK_MESSAGE


async def test_agent_stops_after_maximum_steps():
    llm = FakeLLM(
        [
            model_tool_turn(
                "list_doctors",
                {},
                call_id=f"call-{index}",
            )
            for index in range(6)
        ]
    )

    executor = FakeExecutor()

    result = await run_booking_agent(
        llm=llm,
        executor=executor,
        messages=[
            {
                "role": "user",
                "parts": [{"text": "Find a doctor."}],
            }
        ],
        today=FIXED_NOW.date(),
        clinic_timezone="Asia/Kolkata",
    )

    assert result == SAFE_FALLBACK_MESSAGE
    assert len(llm.calls) == 6
    assert len(executor.calls) == 6


async def test_agent_does_not_modify_original_messages():
    original_messages = [
        {
            "role": "user",
            "parts": [{"text": "Find a doctor."}],
        }
    ]

    llm = FakeLLM(
        [
            model_tool_turn(
                "list_doctors",
                {},
            ),
            model_text_turn("Here are the available doctors."),
        ]
    )

    await run_booking_agent(
        llm=llm,
        executor=FakeExecutor(),
        messages=original_messages,
        today=FIXED_NOW.date(),
        clinic_timezone="Asia/Kolkata",
    )

    assert original_messages == [
        {
            "role": "user",
            "parts": [{"text": "Find a doctor."}],
        }
    ]
