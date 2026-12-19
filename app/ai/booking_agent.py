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


async def run_booking_agent(
    llm: ToolCallingLLM,
    executor: BookingToolExecutor,
    messages: list[dict[str, Any]],
    today: date,
    clinic_timezone: str,
) -> str:
    """
    Run the booking conversation using Gemini and deterministic tools.

    The executor receives no organization ID from the model.
    Organization isolation is enforced by the executor instance.
    """

    if not messages:
        raise ValueError("Conversation messages cannot be empty.")

    if not clinic_timezone.strip():
        raise ValueError("Clinic timezone cannot be empty.")

    system = BOOKING_AGENT_SYSTEM_PROMPT.format(
        today=today.isoformat(),
        clinic_timezone=clinic_timezone,
    )

    declarations = get_tool_declarations()

    # Keep the caller's original list unchanged.
    conversation = list(messages)

    for _ in range(MAX_AGENT_STEPS):
        turn = await llm.generate_with_tools(
            system=system,
            messages=conversation,
            declarations=declarations,
        )

        # No tool calls means Gemini has finished its turn.
        if not turn.tool_calls:
            if turn.text and turn.text.strip():
                return turn.text.strip()

            return SAFE_FALLBACK_MESSAGE

        # Preserve the complete model message, including function-call
        # metadata and thought signatures supplied by the SDK.
        if turn.assistant_message is None:
            return SAFE_FALLBACK_MESSAGE

        conversation.append(turn.assistant_message)

        for tool_call in turn.tool_calls:
            result = await executor.execute(
                tool_name=tool_call.name,
                arguments=tool_call.arguments,
            )

            # Gemini function responses belong in a user message.
            # Include the call ID when supplied by Gemini.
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

    return SAFE_FALLBACK_MESSAGE
