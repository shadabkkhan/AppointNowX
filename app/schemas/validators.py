import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

def validate_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Invalid timezone") from None

    return value


def normalize_phone(value: object) -> object:
    if value is None or not isinstance(value, str):
        return value

    normalized = re.sub(r"[\s()\-]", "", value)

    if not re.fullmatch(r"\+?[0-9]{7,15}", normalized):
        raise ValueError("Invalid phone No.")

    return normalized