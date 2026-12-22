"""Domain models, enums, and serialization helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utc_now() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(timezone.utc)


def to_iso(dt: datetime | None) -> str | None:
    """Serialize a UTC datetime to ISO-8601 string."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def from_iso(value: str | None) -> datetime | None:
    """Parse an ISO-8601 string into a timezone-aware UTC datetime."""
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def mask_secret(secret: str) -> str:
    """Return a non-sensitive masked preview of a signing secret."""
    if not secret:
        return ""
    if len(secret) <= 10:
        return "****"
    return f"{secret[:6]}...{secret[-4:]}"


class EndpointStatus(str, Enum):
    ACTIVE = "active"
    DISABLED = "disabled"


class CircuitState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class DeliveryStatus(str, Enum):
    PENDING = "pending"
    IN_FLIGHT = "in_flight"
    SUCCEEDED = "succeeded"
    RETRYING = "retrying"
    DEAD_LETTER = "dead_letter"


@dataclass(frozen=True)
class Endpoint:
    """Subscribed webhook receiver endpoint."""

    id: str
    url: str
    event_types: list[str]
    signing_secret: str
    description: str = ""
    status: EndpointStatus = EndpointStatus.ACTIVE
    custom_headers: dict[str, str] = field(default_factory=dict)
    previous_secret: str | None = None
    previous_secret_expires_at: datetime | None = None
    circuit_state: CircuitState = CircuitState.CLOSED
    consecutive_failures: int = 0
    circuit_opened_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def active_secrets(self, now: datetime | None = None) -> list[str]:
        """Return signing secrets valid at ``now`` (current first, then grace-period previous)."""
        current_time = now or utc_now()
        secrets_list = [self.signing_secret]
        if (
            self.previous_secret
            and self.previous_secret_expires_at
            and current_time < self.previous_secret_expires_at
        ):
            secrets_list.append(self.previous_secret)
        return secrets_list

    def to_dict(self, *, include_secret: bool = False) -> dict[str, Any]:
        """Serialize endpoint for API responses; masks secrets unless explicitly requested."""
        data: dict[str, Any] = {
            "id": self.id,
            "url": self.url,
            "event_types": list(self.event_types),
            "description": self.description,
            "status": self.status.value,
            "custom_headers": dict(self.custom_headers),
            "signing_secret_preview": mask_secret(self.signing_secret),
            "has_previous_secret": self.previous_secret is not None,
            "previous_secret_expires_at": to_iso(self.previous_secret_expires_at),
            "circuit_state": self.circuit_state.value,
            "consecutive_failures": self.consecutive_failures,
            "circuit_opened_at": to_iso(self.circuit_opened_at),
            "created_at": to_iso(self.created_at),
            "updated_at": to_iso(self.updated_at),
        }
        if include_secret:
            data["signing_secret"] = self.signing_secret
        return data


@dataclass(frozen=True)
class Event:
    """Immutable domain event ingested into the bus."""

    id: str
    event_type: str
    payload: dict[str, Any]
    payload_json: str
    idempotency_key: str | None = None
    correlation_id: str | None = None
    created_at: datetime = field(default_factory=utc_now)

    def to_dict(self, *, include_payload: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "event_type": self.event_type,
            "idempotency_key": self.idempotency_key,
            "correlation_id": self.correlation_id,
            "created_at": to_iso(self.created_at),
        }
        if include_payload:
            data["payload"] = self.payload
        return data


@dataclass(frozen=True)
class DeliveryAttempt:
    """Recorded outcome of a single HTTP delivery attempt."""

    id: str
    delivery_id: str
    attempt_number: int
    http_status: int | None
    response_body: str | None
    error_message: str | None
    latency_ms: int
    succeeded: bool
    attempted_at: datetime = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "delivery_id": self.delivery_id,
            "attempt_number": self.attempt_number,
            "http_status": self.http_status,
            "response_body": self.response_body,
            "error_message": self.error_message,
            "latency_ms": self.latency_ms,
            "succeeded": self.succeeded,
            "attempted_at": to_iso(self.attempted_at),
        }


@dataclass(frozen=True)
class Delivery:
    """Queued delivery job binding an event to a single endpoint."""

    id: str
    event_id: str
    endpoint_id: str
    status: DeliveryStatus
    attempt_count: int
    max_attempts: int
    next_attempt_at: datetime
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    last_http_status: int | None = None
    last_error: str | None = None
    completed_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "event_id": self.event_id,
            "endpoint_id": self.endpoint_id,
            "status": self.status.value,
            "attempt_count": self.attempt_count,
            "max_attempts": self.max_attempts,
            "next_attempt_at": to_iso(self.next_attempt_at),
            "last_http_status": self.last_http_status,
            "last_error": self.last_error,
            "completed_at": to_iso(self.completed_at),
            "created_at": to_iso(self.created_at),
            "updated_at": to_iso(self.updated_at),
        }


@dataclass(frozen=True)
class DeliveryTask:
    """Hydrated delivery job returned when a worker claims a task."""

    delivery: Delivery
    event: Event
    endpoint: Endpoint


@dataclass(frozen=True)
class HttpResult:
    """Result of executing an outbound HTTP webhook POST request."""

    status_code: int | None
    response_body: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    error_message: str | None = None
    latency_ms: int = 0
    retryable_error: bool = False
