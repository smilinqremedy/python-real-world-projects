"""Tests for input validation, wildcard matching, and retry/backoff logic."""

from __future__ import annotations

import random
from datetime import datetime, timezone

import pytest

from webhook_engine.exceptions import PayloadTooLargeError, ValidationError
from webhook_engine.retry import (
    compute_backoff_seconds,
    is_retryable_status,
    is_success_status,
    parse_retry_after,
)
from webhook_engine.validation import (
    event_matches_patterns,
    validate_event_patterns,
    validate_event_type,
    validate_idempotency_key,
    validate_payload,
)


def test_event_type_and_pattern_matching() -> None:
    assert validate_event_type("order.created") == "order.created"
    assert validate_event_patterns(["order.*", "order.*", "user.deleted"]) == [
        "order.*",
        "user.deleted",
    ]
    assert event_matches_patterns("order.created", ["order.*"])
    assert event_matches_patterns("order.refund.issued", ["order.*"])
    assert event_matches_patterns("anything.here", ["*"])
    assert not event_matches_patterns("orders.created", ["order.*"])
    assert not event_matches_patterns("user.created", ["order.*"])

    for bad in ["", "Order.Created", "order..created", "order.", ".order", "order created"]:
        with pytest.raises(ValidationError):
            validate_event_type(bad)

    with pytest.raises(ValidationError):
        validate_event_patterns([])
    with pytest.raises(ValidationError):
        validate_event_patterns(["order.*.paid"])


def test_payload_and_idempotency_validation() -> None:
    payload, serialized = validate_payload({"b": 2, "a": 1}, max_bytes=1024)
    assert payload == {"b": 2, "a": 1}
    assert serialized == '{"a":1,"b":2}'

    with pytest.raises(PayloadTooLargeError):
        validate_payload({"data": "x" * 200}, max_bytes=50)

    with pytest.raises(ValidationError):
        validate_payload(["not", "a", "dict"], max_bytes=1024)

    with pytest.raises(ValidationError):
        validate_payload({"value": float("nan")}, max_bytes=1024)

    with pytest.raises(ValidationError):
        validate_payload({"value": float("inf")}, max_bytes=1024)

    assert validate_idempotency_key("idem_key:123") == "idem_key:123"
    assert validate_idempotency_key("   ") is None
    with pytest.raises(ValidationError):
        validate_idempotency_key("bad key with spaces!")


def test_retry_status_classification() -> None:
    assert is_success_status(200)
    assert is_success_status(204)
    assert not is_success_status(400)
    assert not is_success_status(None)

    assert is_retryable_status(None)
    assert is_retryable_status(408)
    assert is_retryable_status(429)
    assert is_retryable_status(500)
    assert is_retryable_status(503)
    assert not is_retryable_status(400)
    assert not is_retryable_status(404)
    assert not is_retryable_status(302)


def test_backoff_and_retry_after() -> None:
    # Deterministic without jitter
    assert compute_backoff_seconds(1, base_seconds=5, max_seconds=60, jitter_ratio=0.0) == 5
    assert compute_backoff_seconds(2, base_seconds=5, max_seconds=60, jitter_ratio=0.0) == 10
    assert compute_backoff_seconds(5, base_seconds=5, max_seconds=60, jitter_ratio=0.0) == 60

    # Honors Retry-After capped at max_seconds
    assert (
        compute_backoff_seconds(
            1, base_seconds=5, max_seconds=60, jitter_ratio=0.0, retry_after_seconds=45
        )
        == 45
    )
    assert (
        compute_backoff_seconds(
            1, base_seconds=5, max_seconds=60, jitter_ratio=0.0, retry_after_seconds=999
        )
        == 60
    )

    # Jitter stays within bounds
    rng = random.Random(42)
    for _ in range(20):
        d = compute_backoff_seconds(2, base_seconds=10, max_seconds=60, jitter_ratio=0.25, rng=rng)
        assert 15.0 <= d <= 25.0

    # Retry-After parsing (delta seconds and HTTP-date)
    assert parse_retry_after("120") == 120.0
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    assert parse_retry_after("Thu, 01 Jan 2026 12:01:30 GMT", now=now) == 90.0
    assert parse_retry_after("invalid-date", now=now) is None
