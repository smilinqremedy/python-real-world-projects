"""Input validation and event-type pattern matching."""

from __future__ import annotations

import json
import re
from typing import Any

from .exceptions import PayloadTooLargeError, ValidationError

_EVENT_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
_EVENT_PATTERN_RE = re.compile(r"^(\*|[a-z0-9][a-z0-9._-]{0,125}(\.\*)?)$")
_IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def validate_event_type(event_type: Any) -> str:
    """Validate a concrete event type (e.g., ``order.created``)."""
    if not isinstance(event_type, str) or not event_type.strip():
        raise ValidationError("event_type must be a non-empty string")
    value = event_type.strip()
    if not _EVENT_TYPE_RE.match(value) or ".." in value or value.endswith("."):
        raise ValidationError(
            "event_type must be lowercase alphanumeric with '.', '_', or '-' "
            "(no leading/trailing/consecutive dots, max 128 chars)"
        )
    return value


def validate_event_patterns(patterns: Any) -> list[str]:
    """Validate and deduplicate subscription event patterns (e.g., ``['order.*', 'user.created']``)."""
    if not isinstance(patterns, list) or not patterns:
        raise ValidationError("event_types must be a non-empty list of patterns")
    if len(patterns) > 50:
        raise ValidationError("event_types cannot contain more than 50 patterns")

    normalized: list[str] = []
    seen: set[str] = set()
    for item in patterns:
        if not isinstance(item, str) or not item.strip():
            raise ValidationError("Each event_type pattern must be a non-empty string")
        pattern = item.strip()
        if not _EVENT_PATTERN_RE.match(pattern) or ".." in pattern:
            raise ValidationError(
                f"Invalid event pattern {pattern!r}. Use '*', exact type like 'order.created', "
                "or prefix wildcard like 'order.*'."
            )
        if pattern not in seen:
            seen.add(pattern)
            normalized.append(pattern)
    return normalized


def event_matches_patterns(event_type: str, patterns: list[str]) -> bool:
    """Return True if ``event_type`` matches any subscription pattern."""
    for pattern in patterns:
        if pattern == "*" or pattern == event_type:
            return True
        if pattern.endswith(".*"):
            prefix = pattern[:-1]  # keep trailing dot, e.g. "order."
            if event_type.startswith(prefix):
                return True
    return False


def validate_payload(payload: Any, *, max_bytes: int) -> tuple[dict[str, Any], str]:
    """Validate JSON object payload and enforce maximum serialized byte size."""
    if not isinstance(payload, dict):
        raise ValidationError("payload must be a JSON object")
    try:
        serialized = json.dumps(
            payload,
            separators=(",", ":"),
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"payload is not JSON-serializable: {exc}") from exc

    encoded_len = len(serialized.encode("utf-8"))
    if encoded_len > max_bytes:
        raise PayloadTooLargeError(
            f"payload size ({encoded_len} bytes) exceeds maximum ({max_bytes} bytes)"
        )
    return payload, serialized


def validate_idempotency_key(key: Any) -> str | None:
    """Validate an optional idempotency key."""
    if key is None:
        return None
    if not isinstance(key, str):
        raise ValidationError("idempotency_key must be a string")
    value = key.strip()
    if not value:
        return None
    if not _IDEMPOTENCY_KEY_RE.match(value):
        raise ValidationError(
            "idempotency_key may only contain letters, digits, '.', '_', ':', '-' (max 128 chars)"
        )
    return value


def validate_description(description: Any) -> str:
    """Validate optional human-readable description."""
    if description is None:
        return ""
    if not isinstance(description, str):
        raise ValidationError("description must be a string")
    value = description.strip()
    if len(value) > 500:
        raise ValidationError("description must be <= 500 characters")
    return value


def validate_pagination(limit: int, offset: int, *, max_limit: int = 200) -> tuple[int, int]:
    """Validate pagination bounds."""
    if limit < 1 or limit > max_limit:
        raise ValidationError(f"limit must be between 1 and {max_limit}")
    if offset < 0:
        raise ValidationError("offset must be >= 0")
    return limit, offset
