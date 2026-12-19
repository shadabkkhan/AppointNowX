from pydantic import BaseModel, ConfigDict
from typing import Literal
from datetime import date


class PatientMessageAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: Literal["book", "info", "other"]
    appointment_type: str | None = None
    preferred_date: date | None = None
    preferred_time_of_day: Literal["morning", "afternoon", "evening"] | None = None