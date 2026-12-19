import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from google import genai
from google.genai import errors, types, _interactions_errors as interactions_errors
from pydantic import BaseModel, ValidationError

from app.ai.errors import (
    AIResponseInvalidError,
    AIRateLimitedError,
    AIServiceError,
    AIUnavailableError,
)

from app.ai.booking_agent import LLMTurn, ToolCall

logger = logging.getLogger(__name__)

RawGeminiCall = Callable[
    [str, str, list[dict[str, Any]], float],
    Awaitable[str],
]


class GeminiClient:
    """Async wrapper around the Gemini Interactions API."""

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout_seconds: float = 30,
        max_retries: int = 2,
        raw_call: RawGeminiCall | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("Gemini API key is required.")

        if not model:
            raise ValueError("Gemini model is required.")

        if timeout_seconds <= 0:
            raise ValueError("Timeout must be greater than zero.")

        if not 0 <= max_retries <= 5:
            raise ValueError("Maximum retries must be between 0 and 5.")

        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries

        self._raw_call = raw_call
        self._client: genai.Client | None = None

        if raw_call is None:
            self._client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(
                    timeout=int(timeout_seconds * 1000),
                    retry_options=types.HttpRetryOptions(
                        attempts=1,
                    ),
                ),
            )

    async def _generate_raw(
        self,
        system_prompt: str,
        user_text: str,
        response_schema: list[dict[str, Any]],
    ) -> str:
        
        """Make one raw Gemini request."""

        response_format = [
            {
                "type": "text",
                "mime_type": "application/json",
                "schema": response_schema,
            }
        ]

        if self._raw_call is not None:
            return await self._raw_call(
                system_prompt,
                user_text,
                response_format,
                self.timeout_seconds,
            )

        if self._client is None:
            raise AIServiceError("Gemini client is not initialized.")

        interaction = await self._client.aio.interactions.create(
            model=self.model,
            input=user_text,
            system_instruction=system_prompt,
            response_format=response_format,
            timeout=self.timeout_seconds,
            automatic_continuation=False,
        )

        return interaction.output_text or ""

    async def generate_structured(
        self,
        system: str,
        user_text: str,
        schema: type[BaseModel],
    ) -> BaseModel:
        """Generate and validate structured output."""

        if not system.strip():
            raise ValueError("System prompt cannot be empty.")

        if not user_text.strip():
            raise ValueError("User text cannot be empty.")

        response_schema = schema.model_json_schema()

        invalid_retries = 0
        transient_retries = 0

        while True:
            try:
                raw_output = await self._generate_raw(
                    system_prompt=system,
                    user_text=user_text,
                    response_schema=response_schema,
                )

                if not isinstance(raw_output, str):
                    raise AIResponseInvalidError(
                        "Gemini returned an invalid response type."
                    )

                if not raw_output or not raw_output.strip():
                    raise AIResponseInvalidError(
                        "Gemini returned an empty response."
                    )

                return schema.model_validate_json(raw_output)

            except AIResponseInvalidError:
                if invalid_retries >= 1:
                    logger.error("Gemini structured response invalid after retry.")
                    raise

                invalid_retries += 1
                logger.warning("Gemini structured response invalid; retrying.")

            except ValidationError:
                if invalid_retries >= 1:
                    logger.error("Gemini structured response invalid after retry.")
                    raise AIResponseInvalidError(
                        "Gemini returned an invalid structured response."
                    ) from None

                invalid_retries += 1
                logger.warning("Gemini structured response invalid; retrying.")

            except interactions_errors.APIConnectionError:
                if transient_retries >= self.max_retries:
                    logger.error("Gemini connection retries exhausted.")
                    raise AIUnavailableError(
                        "Gemini service is unavailable."
                    ) from None

                transient_retries += 1
                logger.warning(
                    "Gemini connection error; retry %d/%d.",
                    transient_retries,
                    self.max_retries,
                )


            except interactions_errors.APIError as exc:
                status_code = exc.status_code

                if status_code == 429:
                    if transient_retries >= self.max_retries:
                        logger.error(
                            "Gemini API retries exhausted; status=%s.",
                            status_code,
                        )
                        raise AIRateLimitedError(
                            "Gemini rate limit exceeded."
                        ) from None

                elif status_code is not None and 500 <= status_code <= 599:
                    if transient_retries >= self.max_retries:
                        logger.error(
                            "Gemini API retries exhausted; status=%s.",
                            status_code,
                        )
                        raise AIUnavailableError(
                            "Gemini service is unavailable."
                        ) from None

                else:
                    logger.error("Gemini request rejected; status=%s.", status_code)
                    raise AIServiceError(
                        "Gemini request failed."
                    ) from None

                transient_retries += 1
                logger.warning(
                    "Gemini API error; status=%s, retry %d/%d.",
                    status_code,
                    transient_retries,
                    self.max_retries,
                )
            

            except errors.APIError as exc:
                status_code = exc.code

                if status_code == 429:
                    if transient_retries >= self.max_retries:
                        logger.error(
                            "Gemini API retries exhausted; status=%s.",
                            status_code,
                        )
                        raise AIRateLimitedError(
                            "Gemini rate limit exceeded."
                        ) from None

                elif status_code is not None and 500 <= status_code <= 599:
                    if transient_retries >= self.max_retries:
                        logger.error(
                            "Gemini API retries exhausted; status=%s.",
                            status_code,
                        )
                        raise AIUnavailableError(
                            "Gemini service is unavailable."
                        ) from None

                else:
                    logger.error("Gemini request rejected; status=%s.", status_code)
                    raise AIServiceError(
                        "Gemini request failed."
                    ) from None

                transient_retries += 1
                logger.warning(
                    "Gemini API error; status=%s, retry %d/%d.",
                    status_code,
                    transient_retries,
                    self.max_retries,
                )

            except (httpx.TransportError, TimeoutError):
                if transient_retries >= self.max_retries:
                    logger.error("Gemini transport retries exhausted.")
                    raise AIUnavailableError(
                        "Gemini service is unavailable."
                    ) from None

                transient_retries += 1
                logger.warning(
                    "Gemini transport error; retry %d/%d.",
                    transient_retries,
                    self.max_retries,
                )

            if transient_retries:
                delay = min(2 ** (transient_retries - 1), 8)
            else:
                delay = 0.5

            delay += random.uniform(0, 0.25)

            await asyncio.sleep(delay)



    async def generate_with_tools(
        self,
        system: str,
        messages: list[dict[str, Any]],
        declarations: list[types.FunctionDeclaration],
    ) -> LLMTurn:
        """Generate one model turn with manual function calling."""

        if not system.strip():
            raise ValueError("System prompt cannot be empty.")

        if not messages:
            raise ValueError("Messages cannot be empty.")

        if not declarations:
            raise ValueError("Tool declarations cannot be empty.")

        if self._client is None:
            raise AIServiceError(
                "Gemini tool calling requires an initialized SDK client."
            )

        contents: list[types.Content] = []

        for message in messages:
            try:
                contents.append(
                    types.Content.model_validate(message)
                )
            except ValidationError:
                raise AIResponseInvalidError(
                    "Invalid conversation message."
                ) from None

        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[
                types.Tool(
                    function_declarations=declarations,
                )
            ],
            automatic_function_calling=(
                types.AutomaticFunctionCallingConfig(
                    disable=True,
                )
            ),
        )

        transient_retries = 0

        while True:
            try:
                response = await self._client.aio.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=config,
                )

                if not response.candidates:
                    raise AIResponseInvalidError(
                        "Gemini returned no candidates."
                    )

                model_content = response.candidates[0].content

                if model_content is None or not model_content.parts:
                    raise AIResponseInvalidError(
                        "Gemini returned an empty model response."
                    )

                tool_calls: list[ToolCall] = []
                text_parts: list[str] = []

                for part in model_content.parts:
                    if part.function_call is not None:
                        function_call = part.function_call

                        if not function_call.name:
                            raise AIResponseInvalidError(
                                "Gemini returned a tool call without a name."
                            )

                        arguments = function_call.args or {}

                        if not isinstance(arguments, dict):
                            raise AIResponseInvalidError(
                                "Gemini returned invalid tool arguments."
                            )

                        tool_calls.append(
                            ToolCall(
                                id=function_call.id,
                                name=function_call.name,
                                arguments=arguments,
                            )
                        )

                    elif part.text:
                        text_parts.append(part.text)

                assistant_message = model_content.model_dump(
                    exclude_none=True,
                    mode="python",
                )

                return LLMTurn(
                    text=(
                        "\n".join(text_parts)
                        if text_parts
                        else None
                    ),
                    tool_calls=tool_calls,
                    assistant_message=assistant_message,
                )

            except AIResponseInvalidError:
                raise

            except interactions_errors.APIConnectionError:
                if transient_retries >= self.max_retries:
                    logger.error(
                        "Gemini tool connection retries exhausted."
                    )
                    raise AIUnavailableError(
                        "Gemini service is unavailable."
                    ) from None

                transient_retries += 1

            except (interactions_errors.APIError, errors.APIError) as exc:
                status_code = getattr(
                    exc,
                    "status_code",
                    None,
                )

                if status_code is None:
                    status_code = getattr(exc, "code", None)

                if status_code == 429:
                    if transient_retries >= self.max_retries:
                        raise AIRateLimitedError(
                            "Gemini rate limit exceeded."
                        ) from None

                elif (
                    status_code is not None
                    and 500 <= status_code <= 599
                ):
                    if transient_retries >= self.max_retries:
                        raise AIUnavailableError(
                            "Gemini service is unavailable."
                        ) from None

                else:
                    logger.error(
                        "Gemini tool request rejected; status=%s.",
                        status_code,
                    )
                    raise AIServiceError(
                        "Gemini request failed."
                    ) from None

                transient_retries += 1

            except (httpx.TransportError, TimeoutError):
                if transient_retries >= self.max_retries:
                    raise AIUnavailableError(
                        "Gemini service is unavailable."
                    ) from None

                transient_retries += 1

            logger.warning(
                "Gemini tool request retry %d/%d.",
                transient_retries,
                self.max_retries,
            )

            delay = min(
                2 ** (transient_retries - 1),
                8,
            )
            delay += random.uniform(0, 0.25)

            await asyncio.sleep(delay)


    async def close(self) -> None:
        """Close the asynchronous Gemini client."""

        if self._client is not None:
            await self._client.aio.aclose()
            self._client = None
