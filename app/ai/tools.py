from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.schemas.patients import PatientInfo
from google.genai import types

class ListDoctorsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speciality: str | None = Field(default=None, min_length=2, max_length=100)

    @field_validator("speciality")
    @classmethod
    def normalize_speciality(cls, value: str | None) -> str | None:
        if value is None:
            return None

        normalized = value.strip()
        return normalized or None


class FindSlotsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doctor_id: int = Field(gt=0)
    date: date
    appointment_type: str = Field(min_length=2, max_length=100)

    @field_validator("appointment_type")
    @classmethod
    def normalize_appointment_type(cls, value: str) -> str:
        normalized = value.strip()

        if len(normalized) < 2:
            raise ValueError("Appointment type must contain at least 2 characters.")

        return normalized

class BookAppointmentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doctor_id: int = Field(gt=0)
    appointment_type: str = Field(min_length=2, max_length=100)
    start: datetime
    patient_name: str = Field(min_length=2, max_length=150)
    patient_phone: str = Field(min_length=7, max_length=20)
    patient_email: EmailStr | None = None
    patient_age: int | None = Field(default=None, ge=0, le=130)

    @field_validator("appointment_type")
    @classmethod
    def normalize_appointment_type(cls, value: str) -> str:
        normalized = value.strip()

        if len(normalized) < 2:
            raise ValueError("Appointment type must contain at least 2 characters.")

        return normalized

    @field_validator("start")
    @classmethod
    def require_timezone_offset(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Start time must include a timezone offset.")
        return value

    def to_patient_info(self) -> PatientInfo:
        return PatientInfo(
            name=self.patient_name,
            phone=self.patient_phone,
            email=self.patient_email,
            age=self.patient_age,
        )


def get_tool_declarations() -> list[types.FunctionDeclaration]:
    return [
        types.FunctionDeclaration(
            name="list_doctors",
            description=(
                "List bookable doctors in the current clinic. "
                "Optionally filter by speciality."
            ),
            parameters_json_schema=ListDoctorsArgs.model_json_schema(),
        ),
        types.FunctionDeclaration(
            name="find_available_slots",
            description=(
                "Find available appointment slots for a doctor, date, "
                "and appointment type. Always call this before booking. "
                "Only use a start time returned by this tool."
            ),
            parameters_json_schema=FindSlotsArgs.model_json_schema(),
        ),
        types.FunctionDeclaration(
            name="book_appointment",
            description=(
                "Book an appointment only after the patient explicitly "
                "confirms the doctor, appointment type, date, and time. "
                "Call find_available_slots first and only book a returned "
                "available start time."
            ),
            parameters_json_schema=BookAppointmentArgs.model_json_schema(),
        ),
    ]