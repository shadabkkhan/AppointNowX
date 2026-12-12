import re
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)


DURATION_KEY_PATTERN = re.compile(
    r"^[a-z][a-z0-9_]{1,29}$"
)

DurationMinutes = Annotated[
    int,
    Field(ge=5, le=480, multiple_of=5),
]


class AppointmentDurationsReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    appointment_duration: dict[str, DurationMinutes]

    @field_validator("appointment_duration")
    @classmethod
    def validate_durations(
        cls,
        value: dict[str, int],
    ) -> dict[str, int]:

        if not 1 <= len(value) <= 20:
            raise ValueError(
                "Provide between 1 and 20 appointment types."
            )

        for key in value:
            if not DURATION_KEY_PATTERN.fullmatch(key):
                raise ValueError(
                    "Appointment type keys must be lowercase "
                    "slugs containing 2 to 30 characters."
                )

        return value


class DoctorAppointmentDurationsReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    appointment_duration: dict[str, DurationMinutes]

    @field_validator("appointment_duration")
    @classmethod
    def validate_durations(
        cls,
        value: dict[str, int],
    ) -> dict[str, int]:

        if len(value) > 20:
            raise ValueError(
                "Cannot configure more than 20 appointment types."
            )

        for key in value:
            if not DURATION_KEY_PATTERN.fullmatch(key):
                raise ValueError(
                    "Appointment type keys must be lowercase "
                    "slugs containing 2 to 30 characters."
                )

        return value