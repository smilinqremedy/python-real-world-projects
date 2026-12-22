"""Application service layer coordinating validation, security, and persistence."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any

from .config import Settings
from .database import Database
from .exceptions import ConflictError, NotFoundError, ValidationError
from .logging_config import correlation_id_var
from .models import (
    Delivery,
    DeliveryAttempt,
    DeliveryStatus,
    Endpoint,
    EndpointStatus,
    Event,
    utc_now,
)
from .repository import WebhookRepository
from .security import (
    generate_signing_secret,
    resolve_and_validate_url,
    validate_custom_headers,
)
from .validation import (
    event_matches_patterns,
    validate_description,
    validate_event_patterns,
    validate_event_type,
    validate_idempotency_key,
    validate_pagination,
    validate_payload,
)

logger = logging.getLogger(__name__)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


class WebhookService:
    """High-level domain operations for the webhook delivery engine."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        repository: WebhookRepository | None = None,
        *,
        resolve_dns: bool = True,
    ) -> None:
        self.settings = settings
        self.db = db
        self.repo = repository or WebhookRepository(db)
        self._resolve_dns = resolve_dns

    # ---- Health & metrics ----

    def health_check(self) -> dict[str, Any]:
        db_ok = self.db.ping()
        return {
            "status": "ok" if db_ok else "degraded",
            "database": "connected" if db_ok else "unavailable",
            "environment": self.settings.env,
        }

    def get_metrics(self) -> dict[str, Any]:
        return self.repo.collect_metrics()

    # ---- Endpoints ----

    def create_endpoint(
        self,
        *,
        url: str,
        event_types: list[str],
        description: str = "",
        custom_headers: dict[str, str] | None = None,
    ) -> Endpoint:
        normalized_url, _ips = resolve_and_validate_url(
            url,
            allow_http=self.settings.allow_http,
            allow_private_urls=self.settings.allow_private_urls,
            resolve_dns=self._resolve_dns,
        )
        patterns = validate_event_patterns(event_types)
        desc = validate_description(description)
        headers = validate_custom_headers(custom_headers)
        now = utc_now()

        endpoint = Endpoint(
            id=_new_id("ep"),
            url=normalized_url,
            event_types=patterns,
            signing_secret=generate_signing_secret(),
            description=desc,
            status=EndpointStatus.ACTIVE,
            custom_headers=headers,
            created_at=now,
            updated_at=now,
        )
        created = self.repo.create_endpoint(endpoint)
        logger.info(
            "Registered webhook endpoint",
            extra={"endpoint_id": created.id, "url": created.url, "event_types": created.event_types},
        )
        return created

    def get_endpoint(self, endpoint_id: str) -> Endpoint:
        endpoint = self.repo.get_endpoint(endpoint_id)
        if not endpoint:
            raise NotFoundError(f"Endpoint {endpoint_id!r} not found")
        return endpoint

    def list_endpoints(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Endpoint]:
        limit, offset = validate_pagination(limit, offset)
        status_enum: EndpointStatus | None = None
        if status is not None and status != "":
            try:
                status_enum = EndpointStatus(status.strip().lower())
            except ValueError as exc:
                raise ValidationError(
                    f"Invalid endpoint status {status!r}; expected 'active' or 'disabled'"
                ) from exc
        return self.repo.list_endpoints(status=status_enum, limit=limit, offset=offset)

    def update_endpoint(
        self,
        endpoint_id: str,
        *,
        url: str | None = None,
        event_types: list[str] | None = None,
        description: str | None = None,
        status: str | None = None,
        custom_headers: dict[str, str] | None = None,
    ) -> Endpoint:
        # Ensure endpoint exists first
        self.get_endpoint(endpoint_id)

        validated_url: str | None = None
        if url is not None:
            validated_url, _ips = resolve_and_validate_url(
                url,
                allow_http=self.settings.allow_http,
                allow_private_urls=self.settings.allow_private_urls,
                resolve_dns=self._resolve_dns,
            )

        validated_patterns = validate_event_patterns(event_types) if event_types is not None else None
        validated_desc = validate_description(description) if description is not None else None
        validated_headers = (
            validate_custom_headers(custom_headers) if custom_headers is not None else None
        )
        status_enum: EndpointStatus | None = None
        if status is not None:
            try:
                status_enum = EndpointStatus(status.strip().lower())
            except ValueError as exc:
                raise ValidationError(
                    f"Invalid endpoint status {status!r}; expected 'active' or 'disabled'"
                ) from exc

        updated = self.repo.update_endpoint(
            endpoint_id,
            url=validated_url,
            event_types=validated_patterns,
            description=validated_desc,
            status=status_enum,
            custom_headers=validated_headers,
        )
        if not updated:
            raise NotFoundError(f"Endpoint {endpoint_id!r} not found")
        logger.info("Updated webhook endpoint", extra={"endpoint_id": endpoint_id})
        return updated

    def rotate_endpoint_secret(
        self, endpoint_id: str, *, grace_seconds: int | None = None
    ) -> Endpoint:
        grace = (
            self.settings.secret_rotation_grace_seconds
            if grace_seconds is None
            else grace_seconds
        )
        if grace < 0:
            raise ValidationError("grace_seconds must be >= 0")

        now = utc_now()
        grace_expires = now + timedelta(seconds=grace) if grace > 0 else None
        new_secret = generate_signing_secret()
        updated = self.repo.rotate_endpoint_secret(
            endpoint_id, new_secret, grace_expires, updated_at=now
        )
        if not updated:
            raise NotFoundError(f"Endpoint {endpoint_id!r} not found")
        logger.info(
            "Rotated webhook endpoint signing secret",
            extra={"endpoint_id": endpoint_id, "grace_seconds": grace},
        )
        return updated

    def delete_endpoint(self, endpoint_id: str) -> None:
        if not self.repo.delete_endpoint(endpoint_id):
            raise NotFoundError(f"Endpoint {endpoint_id!r} not found")
        logger.info("Deleted webhook endpoint", extra={"endpoint_id": endpoint_id})

    # ---- Events ----

    def publish_event(
        self,
        *,
        event_type: str,
        payload: dict[str, Any],
        idempotency_key: str | None = None,
        correlation_id: str | None = None,
    ) -> tuple[Event, list[Delivery], bool]:
        """Validate, persist, and fan out an event to all matching active endpoints."""
        valid_type = validate_event_type(event_type)
        valid_payload, payload_json = validate_payload(
            payload, max_bytes=self.settings.max_payload_bytes
        )
        valid_idem_key = validate_idempotency_key(idempotency_key)
        cid = correlation_id or correlation_id_var.get() or _new_id("cid")
        now = utc_now()

        event = Event(
            id=_new_id("evt"),
            event_type=valid_type,
            payload=valid_payload,
            payload_json=payload_json,
            idempotency_key=valid_idem_key,
            correlation_id=cid,
            created_at=now,
        )

        active_endpoints = self.repo.list_active_endpoints()
        matching = [
            ep for ep in active_endpoints if event_matches_patterns(valid_type, ep.event_types)
        ]

        deliveries = [
            Delivery(
                id=_new_id("dlv"),
                event_id=event.id,
                endpoint_id=ep.id,
                status=DeliveryStatus.PENDING,
                attempt_count=0,
                max_attempts=self.settings.max_attempts,
                next_attempt_at=now,
                created_at=now,
                updated_at=now,
            )
            for ep in matching
        ]

        stored_event, stored_deliveries, created = self.repo.create_event_with_deliveries(
            event, deliveries
        )
        logger.info(
            "Event ingested" if created else "Duplicate event deduplicated via idempotency key",
            extra={
                "event_id": stored_event.id,
                "event_type": stored_event.event_type,
                "fanout_count": len(stored_deliveries),
                "idempotent_replay": not created,
                "correlation_id": stored_event.correlation_id,
            },
        )
        return stored_event, stored_deliveries, created

    def get_event(self, event_id: str) -> Event:
        event = self.repo.get_event(event_id)
        if not event:
            raise NotFoundError(f"Event {event_id!r} not found")
        return event

    def list_events(
        self,
        *,
        event_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Event]:
        limit, offset = validate_pagination(limit, offset)
        if event_type is not None and event_type.strip():
            event_type = validate_event_type(event_type)
        else:
            event_type = None
        return self.repo.list_events(event_type=event_type, limit=limit, offset=offset)

    # ---- Deliveries & DLQ ----

    def get_delivery(self, delivery_id: str) -> tuple[Delivery, list[DeliveryAttempt]]:
        delivery = self.repo.get_delivery(delivery_id)
        if not delivery:
            raise NotFoundError(f"Delivery {delivery_id!r} not found")
        attempts = self.repo.list_attempts(delivery_id)
        return delivery, attempts

    def list_deliveries(
        self,
        *,
        status: str | None = None,
        endpoint_id: str | None = None,
        event_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Delivery]:
        limit, offset = validate_pagination(limit, offset)
        status_enum: DeliveryStatus | None = None
        if status is not None and status != "":
            try:
                status_enum = DeliveryStatus(status.strip().lower())
            except ValueError as exc:
                valid = ", ".join(s.value for s in DeliveryStatus)
                raise ValidationError(
                    f"Invalid delivery status {status!r}; expected one of: {valid}"
                ) from exc
        return self.repo.list_deliveries(
            status=status_enum,
            endpoint_id=endpoint_id or None,
            event_id=event_id or None,
            limit=limit,
            offset=offset,
        )

    def replay_delivery(self, delivery_id: str) -> Delivery:
        existing = self.repo.get_delivery(delivery_id)
        if not existing:
            raise NotFoundError(f"Delivery {delivery_id!r} not found")
        if existing.status == DeliveryStatus.IN_FLIGHT:
            raise ConflictError("Cannot replay a delivery that is currently in flight")
        replayed = self.repo.replay_delivery(delivery_id, extra_attempts=self.settings.max_attempts)
        if not replayed:
            raise NotFoundError(f"Delivery {delivery_id!r} not found")
        logger.info(
            "Replayed delivery",
            extra={"delivery_id": delivery_id, "endpoint_id": replayed.endpoint_id},
        )
        return replayed

    def replay_dlq(
        self,
        *,
        endpoint_id: str | None = None,
        event_id: str | None = None,
        limit: int = 100,
    ) -> list[str]:
        limit, _ = validate_pagination(limit, 0, max_limit=500)
        replayed_ids = self.repo.replay_dlq(
            endpoint_id=endpoint_id or None,
            event_id=event_id or None,
            limit=limit,
        )
        logger.info(
            "Bulk replayed dead-letter queue",
            extra={"replayed_count": len(replayed_ids), "endpoint_id": endpoint_id, "event_id": event_id},
        )
        return replayed_ids
