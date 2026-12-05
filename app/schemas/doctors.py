
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    field_validator,
    AliasPath
)


class DoctorCreateReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: SecretStr
    name: str = Field(min_length=2, max_length=150)
    speciality: str = Field(min_length=2, max_length=150)
    qualifications: list[str] | None = None
    years_of_experience: int | None = Field(default=None, ge=0)
    bio: str | None = Field(default=None, max_length=1000)
    languages: list[str] | None = None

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

    @field_validator("name", "speciality")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        return " ".join(value.split())


class DoctorUpdateReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(
        default=None, min_length=2, max_length=150
    )

    speciality: str | None = Field(default=None, min_length=2, max_length=150)
    qualifications: list[str] | None = None
    years_of_experience: int | None = Field(default=None, ge=0)
    bio: str | None = Field(default=None, max_length=1000)
    languages: list[str] | None = None

    @field_validator("name", "speciality", mode="before")
    @classmethod
    def validate_required_text(cls, value: object) -> object:
        if value is None:
            raise ValueError("This field cannot be null")

        if isinstance(value, str):
            return " ".join(value.split())

        return value


class DoctorResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    email: EmailStr = Field(
    validation_alias=AliasPath("users", "email")
    )
    name: str
    speciality: str
    qualifications: list[str] | None
    years_of_experience: int | None
    bio: str | None
    languages: list[str] | None


class DoctorListFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=100)
    speciality: str | None = Field(default=None, max_length=100)
    is_active: bool | None = None
    walk_in: bool | None = None
    on_leave: bool | None = None

    @field_validator("name", "speciality", mode="before")
    @classmethod
    def normalize_filter_text(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned_value = value.strip()
            return cleaned_value or None

        return value


class DoctorListItem(BaseModel):
    id: int
    name: str
    speciality: str
    email: EmailStr
    is_active: bool
    on_leave: bool
    walk_in: bool
    years_of_experience: int | None


class DoctorListResponse(BaseModel):
    items: list[DoctorListItem]
    total: int
    limit: int
    offset: int