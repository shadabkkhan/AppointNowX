
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.ai.booking_agent import (
    LLMTurn,
    OUT_OF_SCOPE_MESSAGE,
    SAFE_FALLBACK_MESSAGE,
    ToolCall,
    _is_unrelated_request,
    run_booking_agent,
)
from app.ai.tool_executor import (
    MAX_TOOL_CALLS,
    MAX_RETURNED_SLOTS,
    ToolExecutor,
    _select_suggested_slots,
    PendingBookingStore,
    ToolExecutor
)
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


class MutableClock:
    """Mutable clock for deterministic confirmation-expiry tests."""

    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current


async def create_booking_test_context(
    client,
    db_session,
    *,
    clock: MutableClock,
):
    """Create an organization, configured doctor, and booking executor."""

    owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    doctor_id = await create_doctor(client, owner)
    await configure_doctor(db_session, doctor_id)

    executor = ToolExecutor(
        session=db_session,
        organization_id=owner.organization_id,
        user_id=owner.id,
        now=FIXED_NOW,
        pending_booking_store=PendingBookingStore(),
        clock=clock,
    )

    booking_arguments = {
        "doctor_id": doctor_id,
        "appointment_type": "consultation",
        "start": BOOKING_START,
        "patient_name": "Test Patient",
        "patient_phone": "9876543210",
    }

    return owner, doctor_id, executor, booking_arguments


async def get_booking_count(
    db_session,
    organization_id: int,
    doctor_id: int,
) -> int:
    return await db_session.scalar(
        select(func.count())
        .select_from(Appointment)
        .where(
            Appointment.organization_id == organization_id,
            Appointment.doctor_id == doctor_id,
        )
    )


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


def test_slot_selection_prefers_distinct_hours() -> None:
    slots = [
        datetime(2026, 12, 21, 9, 0),
        datetime(2026, 12, 21, 9, 15),
        datetime(2026, 12, 21, 9, 30),
        datetime(2026, 12, 21, 10, 0),
        datetime(2026, 12, 21, 10, 15),
        datetime(2026, 12, 21, 11, 0),
        datetime(2026, 12, 21, 12, 0),
        datetime(2026, 12, 21, 14, 0),
        datetime(2026, 12, 21, 15, 0),
    ]

    result = _select_suggested_slots(slots)

    assert result == [
        datetime(2026, 12, 21, 9, 0),
        datetime(2026, 12, 21, 10, 0),
        datetime(2026, 12, 21, 11, 0),
        datetime(2026, 12, 21, 12, 0),
        datetime(2026, 12, 21, 14, 0),
        datetime(2026, 12, 21, 15, 0),
    ]


def test_slot_selection_fills_remaining_suggestions() -> None:
    slots = [
        datetime(2026, 12, 21, 9, 0),
        datetime(2026, 12, 21, 9, 15),
        datetime(2026, 12, 21, 9, 30),
        datetime(2026, 12, 21, 9, 45),
    ]

    result = _select_suggested_slots(slots)

    assert result == slots


def test_slot_selection_respects_limit_and_empty_input() -> None:
    slots = [
        datetime(2026, 12, 21, hour, 0)
        for hour in range(9, 17)
    ]

    result = _select_suggested_slots(slots)

    assert len(result) == MAX_RETURNED_SLOTS
    assert result == slots[:MAX_RETURNED_SLOTS]
    assert _select_suggested_slots([]) == []
    assert _select_suggested_slots(slots, limit=0) == []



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
        user_id=owner.id,
        pending_booking_store=PendingBookingStore(),
    )

    booking_arguments = {
        "doctor_id": doctor_id,
        "appointment_type": "consultation",
        "start": BOOKING_START,
        "patient_name": "Test Patient",
        "patient_phone": "9876543210",
    }

    initial_llm = FakeLLM(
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
                booking_arguments,
                call_id="book-1",
            ),
            model_text_turn(
                "Please review the appointment details and confirm."
            ),
        ]
    )

    initial_result = await run_booking_agent(
        llm=initial_llm,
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

    assert "confirm" in initial_result.lower()
    assert len(initial_llm.calls) == 4
    assert executor._pending_booking is not None

    appointment_count = await db_session.scalar(
        select(func.count())
        .select_from(Appointment)
        .where(
            Appointment.organization_id == owner.organization_id,
            Appointment.doctor_id == doctor_id,
        )
    )

    assert appointment_count == 0

    confirmation_code = executor._pending_booking.confirmation_code

    confirmation_llm = FakeLLM(
        [
            model_tool_turn(
                "book_appointment",
                booking_arguments,
                call_id="book-confirm-1",
            ),
            model_text_turn(
                "Your appointment has been booked successfully."
            ),
        ]
    )

    confirmation_result = await run_booking_agent(
        llm=confirmation_llm,
        executor=executor,
        messages=[
            {
                "role": "user",
                "parts": [{"text": f"CONFIRM {confirmation_code}"}],
            }
        ],
        today=FIXED_NOW.date(),
        clinic_timezone="Asia/Kolkata",
    )

    assert confirmation_result == (
        "Your appointment has been booked successfully."
    )
    assert len(confirmation_llm.calls) == 2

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

    executor = ToolExecutor(
        session=db_session,
        organization_id=organization_a_owner.organization_id,
        user_id=organization_a_owner.id,
        now=FIXED_NOW,
        pending_booking_store=PendingBookingStore(),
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



async def test_pending_booking_confirmation_is_isolated_between_organizations(
    client,
    db_session,
):
    organization_a_owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    doctor_id = await create_doctor(client, organization_a_owner)
    await configure_doctor(db_session, doctor_id)

    organization_b_owner = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    assert (
        organization_a_owner.organization_id
        != organization_b_owner.organization_id
    )

    pending_booking_store = PendingBookingStore()

    booking_arguments = {
        "doctor_id": doctor_id,
        "appointment_type": "consultation",
        "start": BOOKING_START,
        "patient_name": "Test Patient",
        "patient_phone": "9876543210",
    }

    executor_a = ToolExecutor(
        session=db_session,
        organization_id=organization_a_owner.organization_id,
        user_id=organization_a_owner.id,
        now=FIXED_NOW,
        pending_booking_store=pending_booking_store,
    )

    preparation = await executor_a.execute(
        "book_appointment",
        booking_arguments,
    )

    assert preparation["ok"] is True

    confirmation_code = preparation["confirmation_code"]

    executor_b = ToolExecutor(
        session=db_session,
        organization_id=organization_b_owner.organization_id,
        user_id=organization_b_owner.id,
        now=FIXED_NOW,
        pending_booking_store=pending_booking_store,
    )

    executor_b.set_current_user_message(
        f"CONFIRM {confirmation_code}"
    )

    result = await executor_b.execute(
        "book_appointment",
        booking_arguments,
    )

    assert result == {
        "ok": False,
        "error": "doctor_not_found",
    }

    # Clinic A's pending confirmation must remain untouched.
    assert executor_a._pending_booking is not None
    assert (
        executor_a._pending_booking.confirmation_code
        == confirmation_code
    )

    # Clinic B must not acquire Clinic A's pending confirmation.
    assert executor_b._pending_booking is None

    assert await get_booking_count(
        db_session,
        organization_a_owner.organization_id,
        doctor_id,
    ) == 0

    assert await get_booking_count(
        db_session,
        organization_b_owner.organization_id,
        doctor_id,
    ) == 0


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
        user_id=owner.id,
        pending_booking_store=PendingBookingStore(),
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

    pending_booking_store = PendingBookingStore()

    first_executor = ToolExecutor(
        session=db_session,
        organization_id=owner.organization_id,
        now=FIXED_NOW,
        user_id=owner.id,
        pending_booking_store=pending_booking_store,
    )

    first_result = await first_executor.execute(
        "book_appointment",
        booking_arguments,
    )

    assert first_result["ok"] is True
    assert first_result["confirmation_required"] is True

    first_executor.set_current_user_message(
        f"CONFIRM {first_result['confirmation_code']}"
    )

    confirmed_result = await first_executor.execute(
        "book_appointment",
        booking_arguments,
    )

    assert confirmed_result["ok"] is True
    assert confirmed_result.get("appointment") is not None

    second_executor = ToolExecutor(
        session=db_session,
        organization_id=owner.organization_id,
        now=FIXED_NOW,
        user_id=owner.id,
        pending_booking_store=pending_booking_store,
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
        user_id=owner.id,
        pending_booking_store=PendingBookingStore(),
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
    assert first_result["confirmation_required"] is True

    executor.set_current_user_message(
        f"CONFIRM {first_result['confirmation_code']}"
    )

    confirmed_result = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert confirmed_result["ok"] is True
    assert confirmed_result.get("appointment") is not None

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
        user_id=owner.id,
        pending_booking_store=PendingBookingStore(),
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


async def test_agent_preserves_complete_conversation_history():
    user_message = {
        "role": "user",
        "parts": [{"text": "Find a doctor."}],
    }

    conversation_history = [user_message]

    final_assistant_message = {
        "role": "model",
        "parts": [{"text": "Here are the available doctors."}],
    }

    llm = FakeLLM(
        [
            model_tool_turn(
                "list_doctors",
                {},
            ),
            LLMTurn(
                text="Here are the available doctors.",
                tool_calls=[],
                assistant_message=final_assistant_message,
            ),
        ]
    )

    result = await run_booking_agent(
        llm=llm,
        executor=FakeExecutor(),
        messages=conversation_history,
        today=FIXED_NOW.date(),
        clinic_timezone="Asia/Kolkata",
        conversation_history=conversation_history,
    )

    assert result == "Here are the available doctors."
    assert len(conversation_history) == 4

    assert conversation_history[0] == user_message

    assert conversation_history[1]["role"] == "model"
    assert "function_call" in conversation_history[1]["parts"][0]

    function_response = conversation_history[2]["parts"][0][
        "function_response"
    ]
    assert function_response["name"] == "list_doctors"
    assert function_response["response"] == {"ok": True}

    assert conversation_history[3] == final_assistant_message


async def test_unrelated_java_request_does_not_call_llm_or_tools():
    llm = FakeLLM([])
    executor = FakeExecutor()

    result = await run_booking_agent(
        llm=llm,
        executor=executor,
        messages=[
            {
                "role": "user",
                "parts": [{"text": "Explain Java OOP concepts."}],
            }
        ],
        today=FIXED_NOW.date(),
        clinic_timezone="Asia/Kolkata",
    )

    assert result == OUT_OF_SCOPE_MESSAGE
    assert llm.calls == []
    assert executor.calls == []


async def test_unrelated_request_invalidates_pending_booking_confirmation(
    client,
    db_session,
):
    clock = MutableClock(FIXED_NOW)

    owner, doctor_id, executor, arguments = (
        await create_booking_test_context(
            client,
            db_session,
            clock=clock,
        )
    )

    preparation = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert preparation["ok"] is True
    assert preparation["confirmation_required"] is True

    confirmation_code = preparation["confirmation_code"]
    assert executor._pending_booking is not None

    # An unrelated request must invalidate the pending confirmation.
    unrelated_llm = FakeLLM([])

    unrelated_result = await run_booking_agent(
        llm=unrelated_llm,
        executor=executor,
        messages=[
            {
                "role": "user",
                "parts": [{"text": "Explain Java OOP concepts."}],
            }
        ],
        today=FIXED_NOW.date(),
        clinic_timezone="Asia/Kolkata",
    )

    assert unrelated_result == OUT_OF_SCOPE_MESSAGE
    assert unrelated_llm.calls == []
    assert executor._pending_booking is None
    assert executor._invalidated_pending_booking is not None

    # Sending the original confirmation code must not book the appointment.
    confirmation_history = [
        {
            "role": "user",
            "parts": [{"text": f"CONFIRM {confirmation_code}"}],
        }
    ]

    confirmation_llm = FakeLLM(
        [
            model_tool_turn(
                "book_appointment",
                arguments,
                call_id="book-after-unrelated",
            ),
            model_text_turn(
                "I cannot confirm that booking."
            ),
        ]
    )

    await run_booking_agent(
        llm=confirmation_llm,
        executor=executor,
        messages=confirmation_history,
        today=FIXED_NOW.date(),
        clinic_timezone="Asia/Kolkata",
        conversation_history=confirmation_history,
    )

    assert len(confirmation_llm.calls) == 2

    tool_response = next(
        part["function_response"]
        for message in confirmation_history
        for part in message.get("parts", [])
        if "function_response" in part
    )

    assert tool_response["response"] == {
        "ok": False,
        "error": "confirmation_not_received",
    }

    assert executor._pending_booking is None
    assert executor._invalidated_pending_booking is not None

    assert await get_booking_count(
        db_session,
        owner.organization_id,
        doctor_id,
    ) == 0


async def test_agent_rejects_model_booking_call_without_user_confirmation(
    client,
    db_session,
):
    clock = MutableClock(FIXED_NOW)

    owner, doctor_id, executor, arguments = (
        await create_booking_test_context(
            client,
            db_session,
            clock=clock,
        )
    )

    preparation = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert preparation["ok"] is True

    confirmation_code = preparation["confirmation_code"]

    conversation_history = [
        {
            "role": "user",
            "parts": [
                {
                    "text": (
                        "I want to book this consultation. "
                        f"My confirmation code is {confirmation_code}."
                    )
                }
            ],
        }
    ]

    llm = FakeLLM(
        [
            model_tool_turn(
                "book_appointment",
                arguments,
                call_id="book-without-confirm-command",
            ),
            model_text_turn(
                "I cannot confirm that booking."
            ),
        ]
    )

    await run_booking_agent(
        llm=llm,
        executor=executor,
        messages=conversation_history,
        today=FIXED_NOW.date(),
        clinic_timezone="Asia/Kolkata",
        conversation_history=conversation_history,
    )

    assert len(llm.calls) == 2

    tool_response = next(
        part["function_response"]
        for message in conversation_history
        for part in message.get("parts", [])
        if "function_response" in part
    )

    assert tool_response["response"] == {
        "ok": False,
        "error": "confirmation_not_received",
    }

    assert executor._pending_booking is None
    assert executor._invalidated_pending_booking is not None

    assert await get_booking_count(
        db_session,
        owner.organization_id,
        doctor_id,
    ) == 0

async def test_dental_request_is_not_blocked_by_scope_guard():
    llm = FakeLLM(
        [model_text_turn("What type of dental appointment do you need?")]
    )
    executor = FakeExecutor()

    result = await run_booking_agent(
        llm=llm,
        executor=executor,
        messages=[
            {
                "role": "user",
                "parts": [{"text": "I have a toothache."}],
            }
        ],
        today=FIXED_NOW.date(),
        clinic_timezone="Asia/Kolkata",
    )

    assert result == "What type of dental appointment do you need?"
    assert len(llm.calls) == 1
    assert executor.calls == []


def test_scope_guard_recognizes_unrelated_topics():
    assert _is_unrelated_request("Teach me Java.")
    assert _is_unrelated_request("Explain object oriented programming.")
    assert _is_unrelated_request("Help me with Spring Boot.")

    assert not _is_unrelated_request("I need a dental appointment.")
    assert not _is_unrelated_request("My tooth hurts.")
    assert not _is_unrelated_request("What are your clinic hours?")
    assert not _is_unrelated_request("Hello")



async def test_executor_rejects_wrong_confirmation_code(
    client,
    db_session,
):
    clock = MutableClock(FIXED_NOW)

    owner, doctor_id, executor, arguments = (
        await create_booking_test_context(
            client,
            db_session,
            clock=clock,
        )
    )

    preparation = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert preparation["ok"] is True
    assert preparation["confirmation_required"] is True

    correct_code = preparation["confirmation_code"]
    wrong_code = (
        "00000000"
        if correct_code != "00000000"
        else "FFFFFFFF"
    )

    executor.set_current_user_message(
        f"CONFIRM {wrong_code}"
    )

    result = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert result == {
        "ok": False,
        "error": "confirmation_not_received",
    }

    assert executor._pending_booking is None

    assert await get_booking_count(
        db_session,
        owner.organization_id,
        doctor_id,
    ) == 0


async def test_executor_rejects_non_confirmation_message(
    client,
    db_session,
):
    clock = MutableClock(FIXED_NOW)

    owner, doctor_id, executor, arguments = (
        await create_booking_test_context(
            client,
            db_session,
            clock=clock,
        )
    )

    preparation = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert preparation["ok"] is True

    executor.set_current_user_message(
        "I want to change my appointment."
    )

    assert executor._pending_booking is None
    assert executor._invalidated_pending_booking is not None

    result = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert result == {
        "ok": False,
        "error": "confirmation_not_received",
    }

    assert executor._invalidated_pending_booking is not None

    assert await get_booking_count(
        db_session,
        owner.organization_id,
        doctor_id,
    ) == 0


async def test_executor_preserves_invalidated_booking_across_turns(
    client,
    db_session,
):
    clock = MutableClock(FIXED_NOW)

    owner, doctor_id, executor, arguments = (
        await create_booking_test_context(
            client,
            db_session,
            clock=clock,
        )
    )

    preparation = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert preparation["ok"] is True, preparation
    original_code = preparation["confirmation_code"]

    # Patient enters the code without the required CONFIRM prefix.
    executor.set_current_user_message(original_code)

    assert executor._pending_booking is None
    assert executor._invalidated_pending_booking is not None

    # Patient then sends the correctly formatted original code.
    executor.set_current_user_message(
        f"CONFIRM {original_code}"
    )

    assert executor._invalidated_pending_booking is not None

    result = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert result == {
        "ok": False,
        "error": "confirmation_not_received",
    }

    assert executor._pending_booking is None
    assert executor._invalidated_pending_booking is not None

    assert await get_booking_count(
        db_session,
        owner.organization_id,
        doctor_id,
    ) == 0


async def test_executor_blocks_repeated_booking_calls_after_confirmation_rejection(
    client,
    db_session,
):
    clock = MutableClock(FIXED_NOW)

    owner, doctor_id, executor, arguments = (
        await create_booking_test_context(
            client,
            db_session,
            clock=clock,
        )
    )

    preparation = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert preparation["ok"] is True, preparation
    original_code = preparation["confirmation_code"]

    # Patient enters the bare code.
    executor.set_current_user_message(original_code)

    # Patient then enters the original code correctly.
    executor.set_current_user_message(
        f"CONFIRM {original_code}"
    )

    first_result = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert first_result == {
        "ok": False,
        "error": "confirmation_not_received",
    }

    # A repeated Gemini tool call must not prepare another code.
    second_result = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert second_result == {
        "ok": False,
        "error": "confirmation_not_received",
    }

    assert executor._pending_booking is None
    assert executor._invalidated_pending_booking is not None


async def test_executor_rejects_expired_confirmation(
    client,
    db_session,
):
    clock = MutableClock(FIXED_NOW)

    owner, doctor_id, executor, arguments = (
        await create_booking_test_context(
            client,
            db_session,
            clock=clock,
        )
    )

    preparation = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert preparation["ok"] is True

    confirmation_code = preparation["confirmation_code"]

    executor.set_current_user_message(
        f"CONFIRM {confirmation_code}"
    )

    assert executor._pending_booking is not None

    # Move the clock beyond the 10-minute confirmation window.
    clock.current += timedelta(minutes=11)

    result = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert result == {
        "ok": False,
        "error": "confirmation_expired",
    }

    assert executor._pending_booking is None
    assert executor._invalidated_pending_booking is None

    assert await get_booking_count(
        db_session,
        owner.organization_id,
        doctor_id,
    ) == 0


async def test_executor_rejects_changed_booking_details(
    client,
    db_session,
):
    clock = MutableClock(FIXED_NOW)

    owner, doctor_id, executor, arguments = (
        await create_booking_test_context(
            client,
            db_session,
            clock=clock,
        )
    )

    preparation = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert preparation["ok"] is True

    confirmation_code = preparation["confirmation_code"]

    executor.set_current_user_message(
        f"CONFIRM {confirmation_code}"
    )

    changed_arguments = {
        **arguments,
        "start": "2026-12-21T09:30:00+05:30",
    }

    result = await executor.execute(
        "book_appointment",
        changed_arguments,
    )

    assert result == {
        "ok": False,
        "error": "booking_details_changed",
    }

    assert executor._pending_booking is None

    assert await get_booking_count(
        db_session,
        owner.organization_id,
        doctor_id,
    ) == 0


async def test_executor_clears_pending_confirmation_on_invalid_arguments(
    client,
    db_session,
):
    clock = MutableClock(FIXED_NOW)

    owner, doctor_id, executor, arguments = (
        await create_booking_test_context(
            client,
            db_session,
            clock=clock,
        )
    )

    preparation = await executor.execute(
        "book_appointment",
        arguments,
    )

    assert preparation["ok"] is True

    confirmation_code = preparation["confirmation_code"]

    executor.set_current_user_message(
        f"CONFIRM {confirmation_code}"
    )

    invalid_arguments = {
        **arguments,
        "patient_phone": "123",
    }

    result = await executor.execute(
        "book_appointment",
        invalid_arguments,
    )

    assert result["ok"] is False
    assert result["error"] == "invalid_arguments"
    assert "patient_phone" in result["fields"]

    assert executor._pending_booking is None
    assert executor._invalidated_pending_booking is None

    assert await get_booking_count(
        db_session,
        owner.organization_id,
        doctor_id,
    ) == 0
