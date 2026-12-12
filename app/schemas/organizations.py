from datetime import datetime
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.models.organization import OrganizationType
from app.schemas.validators import (
    normalize_phone,
    validate_timezone,
)

class OrganizationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    type: OrganizationType
    timezone: str
    phone_number: str | None
    call_phone_number: str | None
    whatsapp_enabled: bool
    chat_enabled: bool
    call_enabled: bool
    appointment_duration: dict[str, int] | None
    created_at: datetime
    updated_at: datetime


class OrganizationUpdateReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=150)
    type: OrganizationType | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=50)

    phone_number: str | None = Field(default=None, max_length=20)
    call_phone_number: str | None = Field(default=None, max_length=20)

    whatsapp_enabled: bool | None = None
    chat_enabled: bool | None = None
    call_enabled: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def validate_explicit_nulls(cls, value: Any) -> Any:
        if isinstance(value, dict):
            non_nullable_fields = {
                "name",
                "type",
                "timezone",
                "whatsapp_enabled",
                "chat_enabled",
                "call_enabled",
            }

            for field in non_nullable_fields:
                if field in value and value[field] is None:
                    raise ValueError(f"{field} cannot be null.")

        return value

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is not None:
            return " ".join(value.split())
        return value

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        if value is not None:
            return validate_timezone(value)
        return value

    @field_validator("phone_number", "call_phone_number", mode="before")
    @classmethod
    def normalize_phone_numbers(cls, value: object) -> object:
        return normalize_phone(value)

    @model_validator(mode="after")
    def validate_non_empty_update(self) -> "OrganizationUpdateReqst":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided.")
        return self
