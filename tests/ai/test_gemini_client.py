
import asyncio
import json

import pytest
import httpx
from google.genai import _interactions_errors as interactions_errors, errors

from app.ai.client import GeminiClient
from app.ai.errors import (
    AIResponseInvalidError,
    AIRateLimitedError,
    AIServiceError,
    AIUnavailableError,
)
from app.ai.schemas import PatientMessageAnalysis
from app.core.config import settings


VALID_OUTPUT = json.dumps({
    "intent": "book",
    "appointment_type": "cleaning",
    "preferred_date": "2026-12-22",
    "preferred_time_of_day": "morning",
})


def run(coroutine):
    return asyncio.run(coroutine)


async def no_sleep(seconds):
    pass



def test_generate_structured_returns_validated_model():
    calls = 0

    async def fake_raw_call(
        system_prompt,
        user_text,
        response_format,
        timeout,
    ):
        nonlocal calls
        calls += 1

        assert response_format[0]["type"] == "text"
        assert response_format[0]["mime_type"] == "application/json"
        assert "schema" in response_format[0]   

        return VALID_OUTPUT

    client = GeminiClient(
        api_key="test-api-key",
        model="test-model",
        raw_call=fake_raw_call,
    )

    result = run(
        client.generate_structured(
            system="Analyze the patient message.",
            user_text="I need a cleaning next Tuesday morning.",
            schema=PatientMessageAnalysis,
        )
    )

    assert isinstance(result, PatientMessageAnalysis)
    assert result.intent == "book"
    assert result.appointment_type == "cleaning"
    assert result.preferred_date.isoformat() == "2026-12-22"
    assert result.preferred_time_of_day == "morning"
    assert calls == 1



def test_invalid_output_retries_once_then_succeeds(monkeypatch):
    monkeypatch.setattr("app.ai.client.asyncio.sleep", no_sleep)

    calls = 0

    async def fake_raw_call(
        system_prompt,
        user_text,
        response_format,
        timeout,
    ):
        nonlocal calls
        calls += 1

        if calls == 1:
            return '{"intent": "invalid"}'

        return VALID_OUTPUT

    client = GeminiClient(
        api_key="test-api-key",
        model="test-model",
        raw_call=fake_raw_call,
    )

    result = run(
        client.generate_structured(
            system="Analyze the message.",
            user_text="Book a cleaning.",
            schema=PatientMessageAnalysis,
        )
    )

    assert isinstance(result, PatientMessageAnalysis)
    assert calls == 2


def test_invalid_output_twice_raises_error(monkeypatch):
    monkeypatch.setattr("app.ai.client.asyncio.sleep", no_sleep)

    calls = 0

    async def fake_raw_call(
        system_prompt,
        user_text,
        response_format,
        timeout,
    ):
        nonlocal calls
        calls += 1
        return '{"intent": "invalid"}'

    client = GeminiClient(
        api_key="test-api-key",
        model="test-model",
        raw_call=fake_raw_call,
    )

    with pytest.raises(AIResponseInvalidError):
        run(
            client.generate_structured(
                system="Analyze the message.",
                user_text="Book a cleaning.",
                schema=PatientMessageAnalysis,
            )
        )

    assert calls == 2




def test_transient_failure_retries_then_succeeds(monkeypatch):
    monkeypatch.setattr("app.ai.client.asyncio.sleep", no_sleep)

    calls = 0

    async def fake_raw_call(
        system_prompt,
        user_text,
        response_format,
        timeout,
    ):
        nonlocal calls
        calls += 1

        if calls == 1:
            raise errors.ServerError(
                503,
                {"error": {"message": "Temporary failure"}},
            )

        return VALID_OUTPUT

    client = GeminiClient(
        api_key="test-api-key",
        model="test-model",
        max_retries=2,
        raw_call=fake_raw_call,
    )

    result = run(
        client.generate_structured(
            system="Analyze the message.",
            user_text="Book a cleaning.",
            schema=PatientMessageAnalysis,
        )
    )

    assert isinstance(result, PatientMessageAnalysis)
    assert calls == 2


def test_exhausted_transient_retries_raise_unavailable(monkeypatch):
    monkeypatch.setattr("app.ai.client.asyncio.sleep", no_sleep)

    calls = 0

    async def fake_raw_call(
        system_prompt,
        user_text,
        response_format,
        timeout,
    ):
        nonlocal calls
        calls += 1

        raise errors.ServerError(
            503,
            {"error": {"message": "Temporary failure"}},
        )

    client = GeminiClient(
        api_key="test-api-key",
        model="test-model",
        max_retries=2,
        raw_call=fake_raw_call,
    )

    with pytest.raises(AIUnavailableError):
        run(
            client.generate_structured(
                system="Analyze the message.",
                user_text="Book a cleaning.",
                schema=PatientMessageAnalysis,
            )
        )

    assert calls == 3


def test_rate_limit_retries_then_raises_correct_error(monkeypatch):
    monkeypatch.setattr("app.ai.client.asyncio.sleep", no_sleep)

    calls = 0

    async def fake_raw_call(
        system_prompt,
        user_text,
        response_format,
        timeout,
    ):
        nonlocal calls
        calls += 1

        raise errors.ClientError(
            429,
            {"error": {"message": "Rate limit"}},
        )

    client = GeminiClient(
        api_key="test-api-key",
        model="test-model",
        max_retries=2,
        raw_call=fake_raw_call,
    )

    with pytest.raises(AIRateLimitedError):
        run(
            client.generate_structured(
                system="Analyze the message.",
                user_text="Book a cleaning.",
                schema=PatientMessageAnalysis,
            )
        )

    assert calls == 3


@pytest.mark.parametrize("status_code", [400, 401, 403])
def test_non_retryable_api_errors_fail_immediately(status_code):
    calls = 0

    async def fake_raw_call(
        system_prompt,
        user_text,
        response_format,
        timeout,
    ):
        nonlocal calls
        calls += 1

        raise errors.ClientError(
            status_code,
            {"error": {"message": "Request rejected"}},
        )

    client = GeminiClient(
        api_key="test-api-key",
        model="test-model",
        max_retries=2,
        raw_call=fake_raw_call,
    )

    with pytest.raises(AIServiceError):
        run(
            client.generate_structured(
                system="Analyze the message.",
                user_text="Book a cleaning.",
                schema=PatientMessageAnalysis,
            )
        )

    assert calls == 1



def test_api_key_is_not_exposed_in_settings_or_errors():
    secret = "test-only-gemini-api-key"

    assert secret not in repr(settings)

    async def fake_raw_call(
        system_prompt,
        user_text,
        response_format,
        timeout,
    ):
        raise errors.ClientError(
            401,
            {"error": {"message": "Unauthorized"}},
        )

    client = GeminiClient(
        api_key=secret,
        model="test-model",
        raw_call=fake_raw_call,
    )

    with pytest.raises(AIServiceError) as exc_info:
        run(
            client.generate_structured(
                system="Analyze the message.",
                user_text="Book a cleaning.",
                schema=PatientMessageAnalysis,
            )
        )

    assert secret not in str(exc_info.value)
    assert secret not in repr(client)


def test_non_string_output_retries_once_then_raises_error(monkeypatch):
    async def fake_sleep(seconds):
        pass

    calls = 0

    async def fake_raw_call(system, user_text, response_format, timeout):
        nonlocal calls
        calls += 1
        return {"intent": "book"}

    monkeypatch.setattr("app.ai.client.asyncio.sleep", fake_sleep)

    client = GeminiClient(
        api_key="test-key",
        model="test-model",
        raw_call=fake_raw_call,
    )

    with pytest.raises(AIResponseInvalidError):
        run(
            client.generate_structured(
                system="Test prompt",
                user_text="I need a cleaning",
                schema=PatientMessageAnalysis,
            )
        )

    assert calls == 2


def test_zero_retries_fails_after_one_transient_error(monkeypatch):
    calls = 0

    async def fake_raw_call(system, user_text, response_format, timeout):
        nonlocal calls
        calls += 1
        raise errors.ServerError(
            503,
            {"error": {"message": "Temporary failure"}},
        )

    client = GeminiClient(
        api_key="test-key",
        model="test-model",
        max_retries=0,
        raw_call=fake_raw_call,
    )

    with pytest.raises(AIUnavailableError):
        run(
            client.generate_structured(
                system="Test prompt",
                user_text="I need a cleaning",
                schema=PatientMessageAnalysis,
            )
        )

    assert calls == 1



def test_interactions_timeout_retries_then_raises_unavailable(monkeypatch):
    async def fake_sleep(seconds):
        pass

    calls = 0
    request = httpx.Request("POST", "https://example.com")

    async def fake_raw_call(system, user_text, response_format, timeout):
        nonlocal calls
        calls += 1
        raise interactions_errors.APITimeoutError(request=request)

    monkeypatch.setattr("app.ai.client.asyncio.sleep", fake_sleep)

    client = GeminiClient(
        api_key="test-key",
        model="test-model",
        max_retries=1,
        raw_call=fake_raw_call,
    )

    with pytest.raises(AIUnavailableError):
        run(
            client.generate_structured(
                system="Test",
                user_text="I need a cleaning",
                schema=PatientMessageAnalysis,
            )
        )

    assert calls == 2


def test_interactions_rate_limit_retries_then_raises(monkeypatch):
    async def fake_sleep(seconds):
        pass

    calls = 0
    request = httpx.Request("POST", "https://example.com")
    response = httpx.Response(429, request=request)

    async def fake_raw_call(system, user_text, response_format, timeout):
        nonlocal calls
        calls += 1
        raise interactions_errors.RateLimitError(
            "Rate limited",
            response=response,
            body={"error": "rate limit"},
        )

    monkeypatch.setattr("app.ai.client.asyncio.sleep", fake_sleep)

    client = GeminiClient(
        api_key="test-key",
        model="test-model",
        max_retries=1,
        raw_call=fake_raw_call,
    )

    with pytest.raises(AIRateLimitedError):
        run(
            client.generate_structured(
                system="Test",
                user_text="I need a cleaning",
                schema=PatientMessageAnalysis,
            )
        )

    assert calls == 2


def test_interactions_server_error_retries_then_raises(monkeypatch):
    async def fake_sleep(seconds):
        pass

    calls = 0
    request = httpx.Request("POST", "https://example.com")
    response = httpx.Response(503, request=request)

    async def fake_raw_call(system, user_text, response_format, timeout):
        nonlocal calls
        calls += 1
        raise interactions_errors.InternalServerError(
            "Server unavailable",
            response=response,
            body={"error": "temporary failure"},
        )

    monkeypatch.setattr("app.ai.client.asyncio.sleep", fake_sleep)

    client = GeminiClient(
        api_key="test-key",
        model="test-model",
        max_retries=1,
        raw_call=fake_raw_call,
    )

    with pytest.raises(AIUnavailableError):
        run(
            client.generate_structured(
                system="Test",
                user_text="I need a cleaning",
                schema=PatientMessageAnalysis,
            )
        )

    assert calls == 2


def test_interactions_bad_request_fails_without_retry():
    calls = 0
    request = httpx.Request("POST", "https://example.com")
    response = httpx.Response(400, request=request)

    async def fake_raw_call(system, user_text, response_format, timeout):
        nonlocal calls
        calls += 1
        raise interactions_errors.BadRequestError(
            "Invalid request",
            response=response,
            body={"error": "invalid request"},
        )

    client = GeminiClient(
        api_key="test-key",
        model="test-model",
        max_retries=2,
        raw_call=fake_raw_call,
    )

    with pytest.raises(AIServiceError):
        run(
            client.generate_structured(
                system="Test",
                user_text="I need a cleaning",
                schema=PatientMessageAnalysis,
            )
        )

    assert calls == 1
