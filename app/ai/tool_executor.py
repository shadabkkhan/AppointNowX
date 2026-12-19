
import logging
from datetime import datetime

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.tools import (
    BookAppointmentArgs,
    FindSlotsArgs,
    ListDoctorsArgs,
)
from app.core.exceptions import (
    DoctorNotFoundError,
    InvalidSlotDateError,
    NoAppointmentTypesConfiguredError,
    SlotNotAvailableError,
    UnknownAppointmentTypeError,
)
from app.schemas.appointments import AppointmentCreateReqst
from app.services.appointment_service import create_appointment
from app.services.doctor_service import list_bookable_doctors
from app.services.slot_service import get_free_slots


logger = logging.getLogger(__name__)

MAX_TOOL_CALLS = 6
MAX_RETURNED_SLOTS = 12


class ToolExecutor:
    """Execute AI-requested booking tools through deterministic services."""

    def __init__(
        self,
        session: AsyncSession,
        organization_id: int,
        now: datetime,
    ) -> None:
        if organization_id <= 0:
            raise ValueError("organization_id must be positive.")

        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware.")

        self.session = session
        self.organization_id = organization_id
        self.now = now

        self._tool_calls = 0
        self._booking_completed = False

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, object],
    ) -> dict[str, object]:
        """Validate and execute one tool call."""

        if self._tool_calls >= MAX_TOOL_CALLS:
            return {
                "ok": False,
                "error": "tool_limit_reached",
            }

        self._tool_calls += 1

        if tool_name == "list_doctors":
            return await self._execute_list_doctors(arguments)

        if tool_name == "find_available_slots":
            return await self._execute_find_slots(arguments)

        if tool_name == "book_appointment":
            if self._booking_completed:
                return {
                    "ok": False,
                    "error": "booking_already_completed",
                }

            return await self._execute_booking(arguments)

        return {
            "ok": False,
            "error": "unknown_tool",
        }

    async def _execute_list_doctors(
        self,
        arguments: dict[str, object],
    ) -> dict[str, object]:
        try:
            args = ListDoctorsArgs.model_validate(arguments)

            doctors = await list_bookable_doctors(
                session=self.session,
                organization_id=self.organization_id,
                speciality=args.speciality,
            )

            return {
                "ok": True,
                "doctors": doctors,
            }

        except ValidationError as exc:
            return self._invalid_arguments(exc)

        except Exception:
            return self._handle_unexpected_error("list_doctors")

    async def _execute_find_slots(
        self,
        arguments: dict[str, object],
    ) -> dict[str, object]:
        try:
            args = FindSlotsArgs.model_validate(arguments)

            availability = await get_free_slots(
                session=self.session,
                organization_id=self.organization_id,
                doctor_id=args.doctor_id,
                target_date=args.date,
                appointment_type=args.appointment_type,
                now=self.now,
            )

            slots = availability["slots"]

            return {
                "ok": True,
                "doctor_id": availability["doctor_id"],
                "date": availability["date"].isoformat(),
                "timezone": availability["timezone"],
                "appointment_type": availability["appointment_type"],
                "duration_minutes": availability["duration_minutes"],
                "slots": [
                    slot.isoformat()
                    for slot in slots[:MAX_RETURNED_SLOTS]
                ],
                "blocked_reason": availability["blocked_reason"],
            }

        except ValidationError as exc:
            return self._invalid_arguments(exc)

        except DoctorNotFoundError:
            return self._domain_error("doctor_not_found")

        except UnknownAppointmentTypeError:
            return self._domain_error("unknown_appointment_type")

        except NoAppointmentTypesConfiguredError:
            return self._domain_error("no_appointment_types")

        except InvalidSlotDateError:
            return self._domain_error("invalid_date")

        except Exception:
            return self._handle_unexpected_error("find_available_slots")

    async def _execute_booking(
        self,
        arguments: dict[str, object],
    ) -> dict[str, object]:
        try:
            args = BookAppointmentArgs.model_validate(arguments)

            booking_data = AppointmentCreateReqst(
                doctor_id=args.doctor_id,
                appointment_type=args.appointment_type,
                start=args.start,
                patient=args.to_patient_info(),
            )

            appointment = await create_appointment(
                session=self.session,
                organization_id=self.organization_id,
                data=booking_data,
                now=self.now,
            )

            # Mark only after the service has successfully committed.
            self._booking_completed = True

            return {
                "ok": True,
                "appointment": {
                    "id": appointment.id,
                    "doctor_id": appointment.doctor_id,
                    "scheduled_start": (
                        appointment.scheduled_start.isoformat()
                    ),
                    "scheduled_end": (
                        appointment.scheduled_end.isoformat()
                    ),
                    "timezone": appointment.timezone,
                    "status": appointment.status.value,
                },
            }

        except ValidationError as exc:
            return self._invalid_arguments(exc)

        except DoctorNotFoundError:
            return self._domain_error("doctor_not_found")

        except SlotNotAvailableError:
            return self._domain_error("slot_not_available")

        except UnknownAppointmentTypeError:
            return self._domain_error("unknown_appointment_type")

        except NoAppointmentTypesConfiguredError:
            return self._domain_error("no_appointment_types")

        except InvalidSlotDateError:
            return self._domain_error("invalid_date")

        except Exception:
            return self._handle_unexpected_error("book_appointment")

    @staticmethod
    def _invalid_arguments(
        exc: ValidationError,
    ) -> dict[str, object]:
        """Return field names only; never echo submitted values."""

        fields = sorted(
            {
                str(error["loc"][0])
                for error in exc.errors()
                if error.get("loc")
            }
        )

        return {
            "ok": False,
            "error": "invalid_arguments",
            "fields": fields,
        }

    @staticmethod
    def _domain_error(
        error_code: str,
    ) -> dict[str, object]:
        return {
            "ok": False,
            "error": error_code,
        }

    @staticmethod
    def _handle_unexpected_error(
        tool_name: str,
    ) -> dict[str, object]:
        logger.exception(
            "Unexpected AI tool execution failure.",
            extra={"tool_name": tool_name},
        )

        return {
            "ok": False,
            "error": "internal_error",
        }
