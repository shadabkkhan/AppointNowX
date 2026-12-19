class AIServiceError(Exception):
    """Base Exception for AI service failures"""


class AIResponseInvalidError(AIServiceError):
    """Raised when ai output cannot be validated against the expected schema"""


class AIRateLimitedError(AIServiceError):
    """Raised when the AI continues rate limiting requests"""


class AIUnavailableError(AIServiceError):
    """Raised when the AI is unavailable"""