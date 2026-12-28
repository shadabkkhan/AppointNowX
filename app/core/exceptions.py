class EmailAlreadyRegisteredError(Exception):
    """Raised when a registration email is already in use."""

    

class InvalidCredentialsError(Exception):
    """Raised when login credentials are invalid"""



class AccountDisabledError(Exception):
    """Raised when credentials is correct but account is disabled"""


class OrganizationNotFoundError(Exception):
    """Raised when the users organization does not exist"""


class PhoneNumberInUseError(Exception):
    """Raised when the organization phone no is already in use"""


class DoctorNotFoundError(Exception):
    """Raised when a doctor does not exist in the callers organization."""


class DoctorAccessDeniedError(Exception):
    """Raised when a doctor try to access another doctor profile."""


class InvalidCurrentPasswordError(Exception):
    pass


class PasswordUnchangedError(Exception):
    pass


class AdminNotFoundError(Exception):
    pass


class AdminSelfModificationError(Exception):
    pass



class NoAppointmentTypesConfiguredError(Exception):
    """Raised when no appointment durations are configured."""


class UnknownAppointmentTypeError(Exception):
    """Raised when an appointment type is not configured."""

    def __init__(self, available_types: tuple[str, ...] = ()) -> None:
        self.available_types = available_types
        super().__init__("Unknown appointment type.")


class InvalidSlotDateError(Exception):
    """Base exception for dates outside the allowed booking range."""


class SlotDateInPastError(InvalidSlotDateError):
    """Raised when the requested date is in the past."""


class SlotDateTooFarError(InvalidSlotDateError):
    """Raised when the requested date exceeds the booking window."""



class SlotNotAvailableError(Exception):
    """Raised when the requested appointment slot is unavailable."""



class AppointmentNotFoundError(Exception):
    """Raised when the appointment doesn't exist in the current org."""


class InvalidStatusTransitionError(Exception):
    """Raised whrn the requested status or transition is invalid"""