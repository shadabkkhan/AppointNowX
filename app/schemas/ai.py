
from pydantic import BaseModel, ConfigDict, Field, field_validator


class AIChatReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000)

    @field_validator("message")
    @classmethod
    def normalize_message(cls, value: str) -> str:
        normalized = value.strip()

        if not normalized:
            raise ValueError("Message cannot be empty.")

        return normalized


class AIChatResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reply: str
    tools_used: list[str]
