
from collections.abc import Sequence
from copy import deepcopy
from typing import Any

import pytest
from httpx import AsyncClient

from app.ai.ai_chat import StaffChatStore
from app.ai.booking_agent import LLMTurn
from app.ai.tool_executor import PendingBookingStore
from app.core.tokens import create_access_token
from app.main import app
from app.models.organization import Organization
from app.models.user import User, UserRole
from tests.factories import make_organization, make_user


pytestmark = pytest.mark.anyio


class FakeGeminiClient:
    """Fake Gemini client for endpoint tests."""

    def __init__(self, responses: Sequence[LLMTurn]) -> None:
        self.responses = list(responses)
        self.calls: list[list[dict[str, Any]]] = []

    async def generate_with_tools(
        self,
        system: str,
        messages: list[dict[str, Any]],
        declarations: list[Any],
    ) -> LLMTurn:
        self.calls.append(deepcopy(messages))

        if not self.responses:
            raise AssertionError("Unexpected Gemini call.")

        return self.responses.pop(0)



class FailOnceGeminiClient:
    """Fake Gemini client that fails on its first request."""

    def __init__(self) -> None:
        self.calls: list[list[dict[str, Any]]] = []

    async def generate_with_tools(
        self,
        system: str,
        messages: list[dict[str, Any]],
        declarations: list[Any],
    ) -> LLMTurn:
        self.calls.append(deepcopy(messages))

        if len(self.calls) == 1:
            from app.ai.errors import AIUnavailableError

            raise AIUnavailableError("Gemini unavailable.")

        return LLMTurn(
            text="I can help with dental appointments.",
            tool_calls=[],
        )


@pytest.fixture(autouse=True)
def isolate_ai_app_state():
    original_chat_store = app.state.staff_chat_store
    original_pending_store = app.state.pending_booking_store
    had_gemini_client = hasattr(app.state, "gemini_client")

    original_gemini_client = getattr(
        app.state,
        "gemini_client",
        None,
    )

    app.state.staff_chat_store = StaffChatStore()
    app.state.pending_booking_store = PendingBookingStore()

    yield

    app.state.staff_chat_store = original_chat_store
    app.state.pending_booking_store = original_pending_store

    if had_gemini_client:
        app.state.gemini_client = original_gemini_client
    elif hasattr(app.state, "gemini_client"):
        del app.state.gemini_client


def auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        organization_id=user.organization_id,
    )

    return {"Authorization": f"Bearer {token}"}


async def test_ai_chat_rejects_unauthenticated_request(
    client: AsyncClient,
) -> None:
    response = await client.post(
        "/api/v1/ai/chat",
        json={"message": "I need a dental appointment."},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


async def test_ai_chat_rejects_doctor_role(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(
        db_session,
        role=UserRole.DOCTOR,
    )

    response = await client.post(
        "/api/v1/ai/chat",
        headers=auth_headers(user),
        json={"message": "I need a dental appointment."},
    )

    assert response.status_code == 403


async def test_ai_chat_rejects_disabled_organization(
    client: AsyncClient,
    db_session,
) -> None:
    organization = await make_organization(
        db_session,
        chat_enabled=False,
    )

    user = await make_user(
        db_session,
        organization=organization,
        role=UserRole.OWNER,
    )

    response = await client.post(
        "/api/v1/ai/chat",
        headers=auth_headers(user),
        json={"message": "I need a dental appointment."},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == (
        "AI chat is disabled for this organization."
    )


async def test_ai_chat_returns_reply_for_owner(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    fake_client = FakeGeminiClient(
        [
            LLMTurn(
                text="I can help you with dental appointments.",
                tool_calls=[],
            )
        ]
    )
    app.state.gemini_client = fake_client

    response = await client.post(
        "/api/v1/ai/chat",
        headers=auth_headers(user),
        json={"message": "I need a dental appointment."},
    )

    assert response.status_code == 200
    assert response.json() == {
        "reply": "I can help you with dental appointments.",
        "tools_used": [],
    }
    assert len(fake_client.calls) == 1


async def test_ai_chat_preserves_conversation_history(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    fake_client = FakeGeminiClient(
        [
            LLMTurn(
                text="I can help you book a dental appointment.",
                tool_calls=[],
            ),
            LLMTurn(
                text="Our clinic can help with appointment scheduling.",
                tool_calls=[],
            ),
        ]
    )
    app.state.gemini_client = fake_client

    headers = auth_headers(user)

    first_response = await client.post(
        "/api/v1/ai/chat",
        headers=headers,
        json={"message": "I need a dental appointment."},
    )

    second_response = await client.post(
        "/api/v1/ai/chat",
        headers=headers,
        json={"message": "Can you help me schedule it?"},
    )

    assert first_response.status_code == 200
    assert second_response.status_code == 200

    assert len(fake_client.calls) == 2

    second_call_messages = fake_client.calls[1]

    assert second_call_messages[0]["role"] == "user"
    assert second_call_messages[0]["parts"][0]["text"] == (
        "I need a dental appointment."
    )

    assert second_call_messages[1]["role"] == "model"
    assert second_call_messages[1]["parts"][0]["text"] == (
        "I can help you book a dental appointment."
    )

    assert second_call_messages[2]["role"] == "user"
    assert second_call_messages[2]["parts"][0]["text"] == (
        "Can you help me schedule it?"
    )


async def test_ai_chat_rejects_blank_message(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    response = await client.post(
        "/api/v1/ai/chat",
        headers=auth_headers(user),
        json={"message": "   "},
    )

    assert response.status_code == 422


async def test_ai_chat_rejects_extra_request_fields(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    response = await client.post(
        "/api/v1/ai/chat",
        headers=auth_headers(user),
        json={
            "message": "I need a dental appointment.",
            "organization_id": user.organization_id,
            "conversation_history": [],
        },
    )

    assert response.status_code == 422


async def test_ai_chat_history_is_isolated_between_staff_users(
    client: AsyncClient,
    db_session,
) -> None:
    organization = await make_organization(db_session)

    owner_1 = await make_user(
        db_session,
        organization=organization,
        role=UserRole.OWNER,
    )
    owner_2 = await make_user(
        db_session,
        organization=organization,
        role=UserRole.ADMIN,
    )

    fake_client = FakeGeminiClient(
        [
            LLMTurn(text="Reply to owner one.", tool_calls=[]),
            LLMTurn(text="Reply to owner two.", tool_calls=[]),
        ]
    )
    app.state.gemini_client = fake_client

    await client.post(
        "/api/v1/ai/chat",
        headers=auth_headers(owner_1),
        json={"message": "I need a dental appointment."},
    )

    await client.post(
        "/api/v1/ai/chat",
        headers=auth_headers(owner_2),
        json={"message": "I need a dental appointment."},
    )

    assert len(fake_client.calls) == 2

    assert len(fake_client.calls[0]) == 1
    assert len(fake_client.calls[1]) == 1


async def test_ai_chat_history_is_isolated_between_organizations(
    client: AsyncClient,
    db_session,
) -> None:
    organization_1 = await make_organization(db_session)
    organization_2 = await make_organization(db_session)

    owner_1 = await make_user(
        db_session,
        organization=organization_1,
        role=UserRole.OWNER,
    )
    owner_2 = await make_user(
        db_session,
        organization=organization_2,
        role=UserRole.OWNER,
    )

    fake_client = FakeGeminiClient(
        [
            LLMTurn(text="Reply to clinic one.", tool_calls=[]),
            LLMTurn(text="Reply to clinic two.", tool_calls=[]),
        ]
    )
    app.state.gemini_client = fake_client

    await client.post(
        "/api/v1/ai/chat",
        headers=auth_headers(owner_1),
        json={"message": "I need a dental appointment."},
    )

    await client.post(
        "/api/v1/ai/chat",
        headers=auth_headers(owner_2),
        json={"message": "I need a dental appointment."},
    )

    assert len(fake_client.calls) == 2

    assert len(fake_client.calls[0]) == 1
    assert len(fake_client.calls[1]) == 1



async def test_ai_chat_does_not_save_history_after_gemini_failure(
    client: AsyncClient,
    db_session,
) -> None:
    user = await make_user(
        db_session,
        role=UserRole.OWNER,
    )

    fake_client = FailOnceGeminiClient()
    app.state.gemini_client = fake_client

    headers = auth_headers(user)

    failed_response = await client.post(
        "/api/v1/ai/chat",
        headers=headers,
        json={"message": "I need a dental appointment."},
    )

    assert failed_response.status_code == 503
    assert failed_response.json()["detail"] == (
        "AI service is temporarily unavailable."
    )

    successful_response = await client.post(
        "/api/v1/ai/chat",
        headers=headers,
        json={"message": "Can you help me schedule an appointment?"},
    )

    assert successful_response.status_code == 200

    assert len(fake_client.calls) == 2

    # The failed request's message must not appear in the next request.
    second_call_messages = fake_client.calls[1]

    assert len(second_call_messages) == 1
    assert second_call_messages[0]["parts"][0]["text"] == (
        "Can you help me schedule an appointment?"
    )
