import re
from typing import Any

SENSITIVE_KEY_PATTERN = re.compile(
    r"(api[_-]?key|secret|token|password|authorization)",
    re.IGNORECASE,
)


def truncate_text(value: Any, max_length: int = 2000) -> str:
    text = "" if value is None else str(value)
    if len(text) <= max_length:
        return text
    return text[:max_length] + "...[truncated]"


def sanitize_metadata(metadata: dict[str, Any] | None, max_length: int = 2000) -> dict[str, Any]:
    if not metadata:
        return {}

    sanitized: dict[str, Any] = {}
    for key, value in metadata.items():
        if SENSITIVE_KEY_PATTERN.search(str(key)):
            sanitized[key] = "***"
        elif isinstance(value, (dict, list)):
            sanitized[key] = truncate_text(value, max_length=max_length)
        else:
            sanitized[key] = truncate_text(value, max_length=max_length)
    return sanitized
