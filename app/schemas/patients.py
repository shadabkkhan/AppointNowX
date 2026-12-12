from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
)

from app.schemas.validators import normalize_phone


class PatientInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=150)
    phone: str = Field(min_length=7, max_length=20)
    email: EmailStr | None = None
    age: int | None = Field(default=None, ge=0, le=130)

    @field_validator("name")
    @classmethod
    def normalized_name(cls, value: str) -> str:
        normalized = " ".join(value.split())

        if len(normalized) < 2:
            raise ValueError(
                "Patient name must contain at least 2 characters."
            )

        return normalized

    @field_validator("phone", mode="before")
    @classmethod
    def normalized_phone_number(cls, value: object) -> object:
        return normalize_phone(value)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower() or None
        return value