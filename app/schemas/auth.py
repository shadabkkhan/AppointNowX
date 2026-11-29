from pydantic import BaseModel, ConfigDict, EmailStr, SecretStr, field_validator

from app.models.user import UserRole

from typing import Literal

class CurrentUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    role: UserRole
    organization_id: int
    is_active: bool
    phone: str | None


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: SecretStr


    @field_validator("email", mode="before")
    @classmethod
    def clean_email(cls, value : object) -> object:
        if isinstance(value, str):
            normal_email = value.strip().lower()

            if not normal_email:
                raise ValueError("Email cannot be empty or whitespace email")
            return normal_email
        return value
    

    @field_validator("password", mode="before")
    @classmethod
    def clean_password(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            raise ValueError("Password cannot be empty or whitespace pass")

        return value


class TokenResponse(BaseModel):

    access_token: str
    token_type: Literal["bearer"]
    expires_in: int
    