
import logging
import re
import secrets

from collections.abc import Callable

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import select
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
    SlotDateInPastError,
    SlotDateTooFarError,
    SlotNotAvailableError,
    UnknownAppointmentTypeError,
)
from app.models.doctor import Doctor
from app.models.organization import Organization
from app.schemas.appointments import AppointmentCreateReqst
from app.services.appointment_service import create_appointment
from app.services.doctor_service import list_bookable_doctors
from app.services.slot_service import get_free_slots


logger = logging.getLogger(__name__)

MAX_TOOL_CALLS = 6
MAX_RETURNED_SLOTS = 6
CONFIRMATION_TTL = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class PendingBooking:
    """Validated booking awaiting patient confirmation."""

    arguments: BookAppointmentArgs
    confirmation_code: str
    expires_at: datetime


@dataclass(slots=True)
class PendingBookingState:
    """Confirmation state belonging to one organization and staff user."""

    pending: PendingBooking | None = None
    invalidated: PendingBooking | None = None


class PendingBookingStore:
    """In-process store for pending booking confirmations."""

    def __init__(self) -> None:
        self._states: dict[tuple[int, int], PendingBookingState] = {}

    def get(
        self,
        organization_id: int,
        user_id: int,
    ) -> PendingBookingState:
        key = (organization_id, user_id)

        if key not in self._states:
            self._states[key] = PendingBookingState()

        return self._states[key]

    def clear(
        self,
        organization_id: int,
        user_id: int,
    ) -> None:
        self._states.pop((organization_id, user_id), None)


def _select_suggested_slots(
    slots: list[datetime],
    limit: int = MAX_RETURNED_SLOTS,
) -> list[datetime]:
    """
    Select a small distributed set of available appointment slots.

    Prefer the earliest available slot from each distinct hour.
    If fewer than `limit` distinct hours are available, fill the
    remaining suggestions with the earliest unselected slots.
    """

    if limit <= 0 or not slots:
        return []

    ordered_slots = sorted(slots)

    selected: list[datetime] = []
    selected_set: set[datetime] = set()
    selected_hours: set[tuple[int, int, int, int]] = set()

    for slot in ordered_slots:
        hour_key = (
            slot.year,
            slot.month,
            slot.day,
            slot.hour,
        )

        if hour_key in selected_hours:
            continue

        selected.append(slot)
        selected_set.add(slot)
        selected_hours.add(hour_key)

        if len(selected) == limit:
            return selected

    for slot in ordered_slots:
        if slot in selected_set:
            continue

        selected.append(slot)

        if len(selected) == limit:
            break

    return sorted(selected)


class ToolExecutor:
    """Execute AI-requested booking tools through deterministic services."""

    def __init__(
        self,
        session: AsyncSession,
        organization_id: int,
        user_id: int,
        now: datetime,
        pending_booking_store: PendingBookingStore,
        clock: Callable[[], datetime] | None = None,
    ) -> None:

        if organization_id <= 0:
            raise ValueError("organization_id must be positive.")

        if user_id <= 0:
            raise ValueError("user_id must be positive.")

        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware.")

        self.session = session
        self.organization_id = organization_id
        self.user_id = user_id
        self.now = now

        self._tool_calls = 0
        self._booking_completed = False
        self._current_user_message = ""
        self._clock = clock or (lambda: datetime.now(timezone.utc))

        self._tools_used: list[str] = []

        self._pending_state = pending_booking_store.get(
            organization_id,
            user_id,
        )

        self._booking_confirmation_rejected_this_turn = False


    def set_current_user_message(self, message: str) -> None:
        """Receive the actual latest patient message from the agent layer."""

        self._current_user_message = message.strip()
        self._booking_confirmation_rejected_this_turn = False
        self._tool_calls = 0

        pending = self._pending_booking

        if pending is None:
            return

        match = re.fullmatch(
            r"CONFIRM\s+([A-F0-9]{8})",
            self._current_user_message,
            flags=re.IGNORECASE,
        )

        valid_confirmation = (
            match is not None
            and secrets.compare_digest(
                match.group(1).upper(),
                pending.confirmation_code,
            )
        )

        if not valid_confirmation:
            self._invalidated_pending_booking = pending
            self._pending_booking = None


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
        self._tools_used.append(tool_name)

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

            suggested_slots = _select_suggested_slots(
                slots,
                limit=MAX_RETURNED_SLOTS,
            )

            return {
                "ok": True,
                "doctor_id": availability["doctor_id"],
                "date": availability["date"].isoformat(),
                "timezone": availability["timezone"],
                "appointment_type": availability["appointment_type"],
                "duration_minutes": availability["duration_minutes"],
                "slots": [
                    slot.isoformat()
                    for slot in suggested_slots
                ],
                "total_slots": len(slots),
                "truncated": len(slots) > len(suggested_slots),
                "blocked_reason": availability["blocked_reason"],
            }

        except ValidationError as exc:
            return self._invalid_arguments(exc)

        except DoctorNotFoundError:
            return self._domain_error("doctor_not_found")

        except UnknownAppointmentTypeError as exc:
            return {
                "ok": False,
                "error": "unknown_appointment_type",
                "available_types": list(exc.available_types),
            }

        except NoAppointmentTypesConfiguredError:
            return self._domain_error("no_appointment_types")

        except SlotDateInPastError:
            return self._domain_error("date_in_past")

        except SlotDateTooFarError:
            return self._domain_error("date_too_far")

        except InvalidSlotDateError:
            return self._domain_error("invalid_date")

        except Exception:
            return self._handle_unexpected_error("find_available_slots")

    async def _prepare_booking_confirmation(
        self,
        args: BookAppointmentArgs,
    ) -> dict[str, object]:
        """Validate booking details and prepare a trusted confirmation summary."""

        doctor_result = await self.session.execute(
            select(Doctor, Organization.timezone)
            .join(
                Organization,
                Organization.id == Doctor.organization_id,
            )
            .where(
                Doctor.id == args.doctor_id,
                Doctor.organization_id == self.organization_id,
            )
        )

        row = doctor_result.one_or_none()

        if row is None:
            return self._domain_error("doctor_not_found")

        doctor, organization_timezone = row

        effective_timezone = (
            doctor.timezone or organization_timezone
        )

        doctor_timezone = ZoneInfo(effective_timezone)
        requested_start = args.start.astimezone(doctor_timezone)

        availability = await get_free_slots(
            session=self.session,
            organization_id=self.organization_id,
            doctor_id=args.doctor_id,
            target_date=requested_start.date(),
            appointment_type=args.appointment_type,
            now=self.now,
        )

        if not any(
            requested_start == available_slot
            for available_slot in availability["slots"]
        ):
            return self._domain_error("slot_not_available")

        patient = args.to_patient_info()

        confirmation_code = secrets.token_hex(4).upper()

        self._pending_booking = PendingBooking(
            arguments=args,
            confirmation_code=confirmation_code,
            expires_at=self._clock() + CONFIRMATION_TTL,
        )

        return {
            "ok": True,
            "confirmation_required": True,
            "summary": {
                "doctor": doctor.name,
                "appointment_type": args.appointment_type,
                "date": requested_start.date().isoformat(),
                "time": requested_start.strftime("%I:%M %p"),
                "timezone": effective_timezone,
                "patient_name": patient.name,
                "patient_phone": patient.phone,
            },
            "confirmation_code": confirmation_code,
            "expires_in_minutes": int(
                CONFIRMATION_TTL.total_seconds() // 60
            ),
        }

    async def _execute_booking(
        self,
        arguments: dict[str, object],
    ) -> dict[str, object]:
        try:
            args = BookAppointmentArgs.model_validate(arguments)

            if self._booking_confirmation_rejected_this_turn:
                return self._domain_error("confirmation_not_received")

            pending = self._pending_booking

            if pending is None:
                invalidated = self._invalidated_pending_booking

                if invalidated is not None:
                    self._booking_confirmation_rejected_this_turn = True

                    if args != invalidated.arguments:
                        self._invalidated_pending_booking = None
                        return self._domain_error("booking_details_changed")

                    return self._domain_error("confirmation_not_received")

                return await self._prepare_booking_confirmation(args)

            if self._clock() >= pending.expires_at:
                self._pending_booking = None
                self._invalidated_pending_booking = None
                return self._domain_error("confirmation_expired")

            if args != pending.arguments:
                self._pending_booking = None
                return self._domain_error("booking_details_changed")

            match = re.fullmatch(
                r"confirm\s+([A-F0-9]{8})",
                self._current_user_message,
                flags=re.IGNORECASE,
            )

            if (
                match is None
                or not secrets.compare_digest(
                    match.group(1).upper(),
                    pending.confirmation_code,
                )
            ):
                return self._domain_error("confirmation_not_received")

            self._pending_booking = None

            booking_data = AppointmentCreateReqst(
                doctor_id=pending.arguments.doctor_id,
                appointment_type=pending.arguments.appointment_type,
                start=pending.arguments.start,
                patient=pending.arguments.to_patient_info(),
            )

            appointment = await create_appointment(
                session=self.session,
                organization_id=self.organization_id,
                data=booking_data,
                now=self.now,
            )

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
            self._pending_booking = None
            self._invalidated_pending_booking = None
            return self._invalid_arguments(exc)

        except DoctorNotFoundError:
            self._pending_booking = None
            return self._domain_error("doctor_not_found")

        except SlotNotAvailableError:
            self._pending_booking = None
            return self._domain_error("slot_not_available")

        except UnknownAppointmentTypeError as exc:
            self._pending_booking = None
            return {
                "ok": False,
                "error": "unknown_appointment_type",
                "available_types": list(exc.available_types),
            }

        except NoAppointmentTypesConfiguredError:
            self._pending_booking = None
            return self._domain_error("no_appointment_types")

        except SlotDateInPastError:
            self._pending_booking = None
            return self._domain_error("date_in_past")

        except SlotDateTooFarError:
            self._pending_booking = None
            return self._domain_error("date_too_far")

        except InvalidSlotDateError:
            self._pending_booking = None
            return self._domain_error("invalid_date")

        except Exception:
            self._pending_booking = None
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

    @property
    def _pending_booking(self) -> PendingBooking | None:
        return self._pending_state.pending


    @_pending_booking.setter
    def _pending_booking(self, value: PendingBooking | None) -> None:
        self._pending_state.pending = value


    @property
    def _invalidated_pending_booking(self) -> PendingBooking | None:
        return self._pending_state.invalidated


    @_invalidated_pending_booking.setter
    def _invalidated_pending_booking(
        self,
        value: PendingBooking | None,
    ) -> None:
        self._pending_state.invalidated = value


    @property
    def tools_used(self) -> list[str]:
        """Return the names of tools executed during this request."""
        return list(self._tools_used)