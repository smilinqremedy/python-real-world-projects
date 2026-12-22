"""Retry classification, exponential backoff with jitter, and Retry-After parsing."""

from __future__ import annotations

import random
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

RETRYABLE_HTTP_STATUSES = frozenset({408, 425, 429})


def is_success_status(status_code: int | None) -> bool:
    """Return True if HTTP status indicates successful receipt (2xx)."""
    return status_code is not None and 200 <= status_code < 300


def is_retryable_status(status_code: int | None) -> bool:
    """Return True if an HTTP status warrants automatic retry."""
    if status_code is None:
        return True
    if status_code >= 500:
        return True
    return status_code in RETRYABLE_HTTP_STATUSES


def parse_retry_after(header_value: str | None, *, now: datetime | None = None) -> float | None:
    """Parse HTTP ``Retry-After`` header (delta-seconds or HTTP-date). Returns seconds >= 0."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None

    # Try integer/float seconds first
    try:
        seconds = float(raw)
        return max(0.0, seconds)
    except ValueError:
        pass

    # Fall back to HTTP-date (RFC 7231)
    try:
        target = parsedate_to_datetime(raw)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        current = now or datetime.now(timezone.utc)
        return max(0.0, (target - current).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def compute_backoff_seconds(
    attempt_number: int,
    *,
    base_seconds: float,
    max_seconds: float,
    jitter_ratio: float = 0.25,
    retry_after_seconds: float | None = None,
    rng: random.Random | None = None,
) -> float:
    """Compute delay before the next retry using capped exponential backoff with jitter.

    ``attempt_number`` is 1-based (1 = delay after first failed attempt).
    """
    exponent = max(0, attempt_number - 1)
    raw_delay = min(max_seconds, base_seconds * (2**exponent))

    if jitter_ratio > 0 and raw_delay > 0:
        rand = rng if rng is not None else random
        jitter_span = raw_delay * jitter_ratio
        # Equal-centered jitter in [raw_delay - span, raw_delay + span], clamped to [0, max_seconds]
        delay = raw_delay + rand.uniform(-jitter_span, jitter_span)
        delay = max(0.0, min(max_seconds, delay))
    else:
        delay = raw_delay

    if retry_after_seconds is not None:
        delay = max(delay, min(max_seconds, max(0.0, retry_after_seconds)))

    return delay
