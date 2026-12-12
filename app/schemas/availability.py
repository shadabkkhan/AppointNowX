
from typing import Any
import re

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.schemas.validators import validate_timezone
from datetime import date

WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)

TIME_PATTERN = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def time_to_minutes(value: str) -> int:
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


class TimeRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: str
    end: str

    @field_validator("start", "end")
    @classmethod
    def validate_time_format(cls, value: str) -> str:
        if not TIME_PATTERN.fullmatch(value):
            raise ValueError("Time must use HH:MM format (24-hour).")
        return value

    @model_validator(mode="after")
    def validate_time_order(self):
        if time_to_minutes(self.end) <= time_to_minutes(self.start):
            raise ValueError("End time must be later than start time.")
        return self


class WeeklyScheduleReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    monday: list[TimeRange] = Field(default_factory=list)
    tuesday: list[TimeRange] = Field(default_factory=list)
    wednesday: list[TimeRange] = Field(default_factory=list)
    thursday: list[TimeRange] = Field(default_factory=list)
    friday: list[TimeRange] = Field(default_factory=list)
    saturday: list[TimeRange] = Field(default_factory=list)
    sunday: list[TimeRange] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_and_sort_ranges(self):
        for day in WEEKDAYS:
            ranges = getattr(self, day)

            if len(ranges) > 4:
                raise ValueError(
                    f"{day} cannot contain more than 4 working ranges."
                )

            sorted_ranges = sorted(
                ranges,
                key=lambda item: time_to_minutes(item.start),
            )

            for previous, current in zip(
                sorted_ranges,
                sorted_ranges[1:],
            ):
                if (
                    time_to_minutes(current.start)
                    < time_to_minutes(previous.end)
                ):
                    raise ValueError(
                        f"{day} contains overlapping working ranges."
                    )

            setattr(self, day, sorted_ranges)

        return self


class AvailabilitySettingsUpdateReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timezone: str | None = None
    max_patient_per_day: int | None = Field(default=None, gt=0)
    walk_in: bool | None = None
    on_leave: bool | None = None

    @field_validator("timezone")
    @classmethod
    def validate_doctor_timezone(
        cls,
        value: str | None,
    ) -> str | None:
        if value is None:
            return None
        return validate_timezone(value)

    @field_validator("walk_in", "on_leave", mode="before")
    @classmethod
    def reject_null_booleans(cls, value: object) -> object:
        if value is None:
            raise ValueError("This field cannot be null.")
        return value


class AvailabilityResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    doctor_id: int
    effective_timezone: str
    appointment_duration: dict[str, int]
    working_schedule: WeeklyScheduleReqst
    break_times: list[dict[str, Any]]
    leaves: list[dict[str, Any]]
    on_leave: bool
    max_patient_per_day: int | None
    walk_in: bool



class BreakTimeReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: list[str] = Field(min_length=1, max_length=7)
    start: str
    end: str
    label: str | None = Field(default=None, max_length=50)

    @field_validator("days")
    @classmethod
    def validate_days(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("Duplicate weekdays are not allowed.")

        invalid_days = set(value) - set(WEEKDAYS)
        if invalid_days:
            raise ValueError("Invalid weekday.")

        return sorted(value, key=WEEKDAYS.index)

    @field_validator("start", "end")
    @classmethod
    def validate_time_format(cls, value: str) -> str:
        if not TIME_PATTERN.fullmatch(value):
            raise ValueError("Time must use HH:MM format (24-hour).")
        return value

    @model_validator(mode="after")
    def validate_time_order(self):
        if time_to_minutes(self.end) <= time_to_minutes(self.start):
            raise ValueError("End time must be later than start time.")
        return self


class BreakTimesUpdateReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    break_times: list[BreakTimeReqst] = Field(max_length=20)

    @model_validator(mode="after")
    def validate_break_overlaps(self):
        for day in WEEKDAYS:
            day_breaks = sorted(
                (
                    item for item in self.break_times
                    if day in item.days
                ),
                key=lambda item: time_to_minutes(item.start),
            )

            for previous, current in zip(day_breaks, day_breaks[1:]):
                if time_to_minutes(current.start) < time_to_minutes(previous.end):
                    raise ValueError(
                        f"Break times overlap on {day}."
                    )

        return self



class LeaveReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_date: date
    end_date: date
    reason: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_date_order(self):
        if self.end_date < self.start_date:
            raise ValueError("End date cannot be before start date.")
        return self


class LeavesUpdateReqst(BaseModel):
    model_config = ConfigDict(extra="forbid")

    leaves: list[LeaveReqst] = Field(max_length=50)

    @model_validator(mode="after")
    def validate_and_sort_leaves(self):
        sorted_leaves = sorted(
            self.leaves,
            key=lambda item: item.start_date,
        )

        for previous, current in zip(sorted_leaves, sorted_leaves[1:]):
            if current.start_date <= previous.end_date:
                raise ValueError("Leave date ranges cannot overlap.")

        self.leaves = sorted_leaves
        return self
