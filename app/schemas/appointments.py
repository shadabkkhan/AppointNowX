
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

from app.models.appointment import AppointmentStatus
from app.schemas.patients import PatientInfo


class AppointmentCreateReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doctor_id: int = Field(gt=0)
    appointment_type: str = Field(min_length=2, max_length=100)
    start: datetime
    patient: PatientInfo
    notes: str | None = Field(default=None, max_length=1000)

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

    @field_validator("notes")
    @classmethod
    def normalize_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None

        normalized = value.strip()
        return normalized or None


class AppointmentCancelReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None

        normalized = value.strip()
        return normalized or None


class AppointmentStatusUpdateReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["confirmed", "completed", "no_show"]


class AppointmentRescheduleReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    new_start: datetime

    @field_validator("new_start")
    @classmethod
    def require_timezone_offset(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("New start time must inlcude a timezone offset")

        return value


class AppointmentResponse(BaseModel):
    id: int
    doctor_id: int
    appointment_type: str
    start: datetime
    end: datetime
    status: AppointmentStatus
    amount: Decimal
    currency: str
    patient_name: str
    patient_phone: str
    cancellation_reason: str | None

    model_config = ConfigDict(from_attributes=True)
