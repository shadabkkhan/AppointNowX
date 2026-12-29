
import re

from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol

from app.ai.prompts import BOOKING_AGENT_SYSTEM_PROMPT
from app.ai.tools import get_tool_declarations


@dataclass(frozen=True, slots=True)
class ToolCall:
    """SDK-independent representation of a model tool call."""

    id: str | None
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class LLMTurn:
    """SDK-independent representation of one model response."""

    text: str | None
    tool_calls: list[ToolCall]
    assistant_message: dict[str, Any] | None = None


class ToolCallingLLM(Protocol):
    """Interface required from the Gemini client."""

    async def generate_with_tools(
        self,
        system: str,
        messages: list[dict[str, Any]],
        declarations: list[Any],
    ) -> LLMTurn:
        ...


class BookingToolExecutor(Protocol):
    """Interface required from the deterministic tool executor."""

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        ...


MAX_AGENT_STEPS = 6

SAFE_FALLBACK_MESSAGE = (
    "I'm sorry, but I couldn't complete that request. "
    "Please try again or contact the clinic."
)

OUT_OF_SCOPE_MESSAGE = (
    "I can help with dental clinic appointments and related services."
)

BOOKING_NOT_CONFIRMED_MESSAGE = (
    "Your appointment has not been booked. "
    "I can only confirm a booking after the booking service "
    "successfully creates the appointment."
)

BOOKING_SCOPE_TERMS = {
    "appointment",
    "appointments",
    "book",
    "booking",
    "schedule",
    "reschedule",
    "cancel",
    "dentist",
    "dental",
    "tooth",
    "teeth",
    "gum",
    "gums",
    "cavity",
    "cavities",
    "cleaning",
    "filling",
    "fillings",
    "root canal",
    "extraction",
    "extractions",
    "braces",
    "aligners",
    "implant",
    "implants",
    "crown",
    "crowns",
    "consultation",
    "checkup",
    "check-up",
    "clinic",
    "clinics",
    "doctor",
    "doctors",
    "dentistry",
    "pain",
    "swelling",
    "bleeding",
    "toothache",
    "oral",
    "mouth",
    "price",
    "pricing",
    "fees",
    "hours",
    "timing",
    "location",
    "address",
}

OUT_OF_SCOPE_TERMS = {
    "java",
    "python",
    "javascript",
    "programming",
    "programmer",
    "coding",
    "code",
    "oop",
    "object oriented",
    "spring boot",
    "react",
    "html",
    "css",
    "database",
    "sql",
    "machine learning",
    "cricket",
    "football",
    "weather",
    "politics",
    "stock market",
}

BOOKING_SUCCESS_PATTERNS = (
    r"\b(?:your|the|this)\s+appointment\s+"
    r"(?:has been|is|was)\s+(?:successfully\s+)?"
    r"(?:booked|confirmed)\b",
    r"\b(?:your|the|this)\s+booking\s+"
    r"(?:has been|is|was)\s+(?:successfully\s+)?"
    r"(?:booked|confirmed)\b",
    r"\b(?:successfully\s+booked|booking\s+confirmed|"
    r"appointment\s+booked)\b",
    r"\bi(?:'ve| have)\s+(?:successfully\s+)?booked\b",
)


def _extract_latest_user_text(
    messages: list[dict[str, Any]],
) -> str:
    """Extract text from the latest user message."""

    for message in reversed(messages):
        if message.get("role") != "user":
            continue

        parts = message.get("parts", [])

        if not isinstance(parts, list):
            return ""

        text_parts = [
            part.get("text", "")
            for part in parts
            if isinstance(part, dict)
            and isinstance(part.get("text"), str)
        ]

        return " ".join(text_parts).strip().lower()

    return ""


def _is_unrelated_request(text: str) -> bool:
    """
    Block clearly unrelated topics before invoking Gemini.

    Dental or clinic-related terms take precedence so that a patient
    mentioning an unrelated word in a dental request is not blocked.
    """

    normalized = re.sub(
        r"[^a-z0-9]+",
        " ",
        text.lower(),
    ).strip()

    if not normalized:
        return False

    has_booking_scope = any(
        re.search(
            rf"\b{re.escape(term)}\b",
            normalized,
        )
        for term in BOOKING_SCOPE_TERMS
    )

    if has_booking_scope:
        return False

    return any(
        re.search(
            rf"\b{re.escape(term)}\b",
            normalized,
        )
        for term in OUT_OF_SCOPE_TERMS
    )


def _claims_booking_success(text: str) -> bool:
    """Detect positive claims that an appointment was booked."""

    normalized = " ".join(text.lower().split())

    return any(
        re.search(pattern, normalized)
        for pattern in BOOKING_SUCCESS_PATTERNS
    )


def _is_successful_booking_result(
    result: dict[str, Any],
) -> bool:
    """
    Accept booking success only when the executor returns
    an actual appointment record.
    """

    if result.get("ok") is not True:
        return False

    appointment = result.get("appointment")

    if not isinstance(appointment, dict):
        return False

    return (
        appointment.get("id") is not None
        and appointment.get("scheduled_start") is not None
        and appointment.get("status") == "confirmed"
    )


async def run_booking_agent(
    llm: ToolCallingLLM,
    executor: BookingToolExecutor,
    messages: list[dict[str, Any]],
    today: date,
    clinic_timezone: str,
    conversation_history: list[dict[str, Any]] | None = None,
) -> str:
    """
    Run the booking conversation using Gemini and deterministic tools.

    The executor receives no organization ID from the model.
    Organization isolation is enforced by the executor instance.

    Booking success is accepted only when the deterministic executor
    returns a successfully created appointment record.
    """

    if not messages:
        raise ValueError("Conversation messages cannot be empty.")

    if not clinic_timezone.strip():
        raise ValueError("Clinic timezone cannot be empty.")

    latest_user_text = _extract_latest_user_text(messages)

    if hasattr(executor, "set_current_user_message"):
        executor.set_current_user_message(latest_user_text)

    system = BOOKING_AGENT_SYSTEM_PROMPT.format(
        today=today.isoformat(),
        clinic_timezone=clinic_timezone,
    )

    conversation = (
        conversation_history
        if conversation_history is not None
        else list(messages)
    )

    def finish(
        text: str,
        assistant_message: dict[str, Any] | None = None,
    ) -> str:
        if assistant_message is not None:
            conversation.append(assistant_message)
        else:
            conversation.append(
                {
                    "role": "model",
                    "parts": [{"text": text}],
                }
            )

        return text

    if _is_unrelated_request(latest_user_text):
        return finish(OUT_OF_SCOPE_MESSAGE)

    declarations = get_tool_declarations()
    booking_created = False

    for _ in range(MAX_AGENT_STEPS):
        turn = await llm.generate_with_tools(
            system=system,
            messages=conversation,
            declarations=declarations,
        )

        if not turn.tool_calls:
            if not turn.text or not turn.text.strip():
                return finish(SAFE_FALLBACK_MESSAGE)

            final_text = turn.text.strip()

            if (
                not booking_created
                and _claims_booking_success(final_text)
            ):
                return finish(BOOKING_NOT_CONFIRMED_MESSAGE)

            return finish(final_text, turn.assistant_message)

        if turn.assistant_message is None:
            return finish(SAFE_FALLBACK_MESSAGE)

        conversation.append(turn.assistant_message)

        for tool_call in turn.tool_calls:
            result = await executor.execute(
                tool_name=tool_call.name,
                arguments=tool_call.arguments,
            )

            if (
                tool_call.name == "book_appointment"
                and _is_successful_booking_result(result)
            ):
                booking_created = True

            function_response: dict[str, Any] = {
                "name": tool_call.name,
                "response": result,
            }

            if tool_call.id is not None:
                function_response["id"] = tool_call.id

            conversation.append(
                {
                    "role": "user",
                    "parts": [
                        {
                            "function_response": function_response,
                        }
                    ],
                }
            )

    return finish(SAFE_FALLBACK_MESSAGE)