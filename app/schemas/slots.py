from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class DoctorSlotsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doctor_id: int
    date: date
    timezone: str
    appointment_type: str
    duration_minutes: int = Field(gt=0)
    slots: list[datetime]
    blocked_reason: str | None = None