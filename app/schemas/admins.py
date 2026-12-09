from datetime import datetime
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    field_validator,
)

from app.models.user import UserRole
from app.schemas.validators import normalize_phone

class AdminCreateReqst(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=False,
    )

    email: EmailStr
    password: SecretStr
    phone: str | None = Field(default=None, max_length=20)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: SecretStr) -> SecretStr:
        password = value.get_secret_value()

        if not password.strip():
            raise ValueError("Password cannot be empty or whitespace.")

        if len(password) < 8:
            raise ValueError("Password must contain at least 8 characters.")

        if len(password.encode("utf-8")) > 72:
            raise ValueError("Password cannot exceed 72 UTF-8 bytes.")

        return value


    @field_validator("phone", mode="before")
    @classmethod
    def normalize_admin_phone(cls, value: object) -> object:
        return normalize_phone(value)


class AdminResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    phone: str | None
    role: UserRole
    is_active: bool
    created_at: datetime