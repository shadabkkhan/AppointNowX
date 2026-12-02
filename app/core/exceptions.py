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