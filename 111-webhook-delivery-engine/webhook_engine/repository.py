"""SQLite repository layer with atomic queue claiming, circuit breaker state, DLQ, and metrics."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from .database import Database
from .models import (
    CircuitState,
    Delivery,
    DeliveryAttempt,
    DeliveryStatus,
    DeliveryTask,
    Endpoint,
    EndpointStatus,
    Event,
    from_iso,
    to_iso,
    utc_now,
)


def _row_to_endpoint(row: sqlite3.Row) -> Endpoint:
    return Endpoint(
        id=row["id"],
        url=row["url"],
        event_types=json.loads(row["event_types_json"]),
        signing_secret=row["signing_secret"],
        description=row["description"],
        status=EndpointStatus(row["status"]),
        custom_headers=json.loads(row["custom_headers_json"]),
        previous_secret=row["previous_secret"],
        previous_secret_expires_at=from_iso(row["previous_secret_expires_at"]),
        circuit_state=CircuitState(row["circuit_state"]),
        consecutive_failures=int(row["consecutive_failures"]),
        circuit_opened_at=from_iso(row["circuit_opened_at"]),
        created_at=from_iso(row["created_at"]) or utc_now(),
        updated_at=from_iso(row["updated_at"]) or utc_now(),
    )


def _row_to_event(row: sqlite3.Row) -> Event:
    payload_json = row["payload_json"]
    return Event(
        id=row["id"],
        event_type=row["event_type"],
        payload=json.loads(payload_json),
        payload_json=payload_json,
        idempotency_key=row["idempotency_key"],
        correlation_id=row["correlation_id"],
        created_at=from_iso(row["created_at"]) or utc_now(),
    )


def _row_to_delivery(row: sqlite3.Row) -> Delivery:
    return Delivery(
        id=row["id"],
        event_id=row["event_id"],
        endpoint_id=row["endpoint_id"],
        status=DeliveryStatus(row["status"]),
        attempt_count=int(row["attempt_count"]),
        max_attempts=int(row["max_attempts"]),
        next_attempt_at=from_iso(row["next_attempt_at"]) or utc_now(),
        lease_owner=row["lease_owner"],
        lease_expires_at=from_iso(row["lease_expires_at"]),
        last_http_status=row["last_http_status"],
        last_error=row["last_error"],
        completed_at=from_iso(row["completed_at"]),
        created_at=from_iso(row["created_at"]) or utc_now(),
        updated_at=from_iso(row["updated_at"]) or utc_now(),
    )


def _row_to_attempt(row: sqlite3.Row) -> DeliveryAttempt:
    return DeliveryAttempt(
        id=row["id"],
        delivery_id=row["delivery_id"],
        attempt_number=int(row["attempt_number"]),
        http_status=row["http_status"],
        response_body=row["response_body"],
        error_message=row["error_message"],
        latency_ms=int(row["latency_ms"]),
        succeeded=bool(row["succeeded"]),
        attempted_at=from_iso(row["attempted_at"]) or utc_now(),
    )


class WebhookRepository:
    """Data access layer for endpoints, events, deliveries, attempts, and metrics."""

    def __init__(self, db: Database) -> None:
        self.db = db

    # ---- Endpoints ----

    def create_endpoint(self, endpoint: Endpoint) -> Endpoint:
        with self.db.transaction(immediate=True) as conn:
            conn.execute(
                """
                INSERT INTO endpoints (
                    id, url, event_types_json, signing_secret, description, status,
                    custom_headers_json, previous_secret, previous_secret_expires_at,
                    circuit_state, consecutive_failures, circuit_opened_at,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    endpoint.id,
                    endpoint.url,
                    json.dumps(endpoint.event_types),
                    endpoint.signing_secret,
                    endpoint.description,
                    endpoint.status.value,
                    json.dumps(endpoint.custom_headers),
                    endpoint.previous_secret,
                    to_iso(endpoint.previous_secret_expires_at),
                    endpoint.circuit_state.value,
                    endpoint.consecutive_failures,
                    to_iso(endpoint.circuit_opened_at),
                    to_iso(endpoint.created_at),
                    to_iso(endpoint.updated_at),
                ),
            )
        return endpoint

    def get_endpoint(self, endpoint_id: str) -> Endpoint | None:
        conn = self.db.get_connection()
        row = conn.execute("SELECT * FROM endpoints WHERE id = ?", (endpoint_id,)).fetchone()
        return _row_to_endpoint(row) if row else None

    def list_endpoints(
        self,
        *,
        status: EndpointStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Endpoint]:
        conn = self.db.get_connection()
        if status is not None:
            rows = conn.execute(
                """
                SELECT * FROM endpoints
                WHERE status = ?
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
                """,
                (status.value, limit, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM endpoints
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [_row_to_endpoint(r) for r in rows]

    def list_active_endpoints(self) -> list[Endpoint]:
        conn = self.db.get_connection()
        rows = conn.execute(
            "SELECT * FROM endpoints WHERE status = 'active' ORDER BY created_at ASC"
        ).fetchall()
        return [_row_to_endpoint(r) for r in rows]

    def update_endpoint(
        self,
        endpoint_id: str,
        *,
        url: str | None = None,
        event_types: list[str] | None = None,
        description: str | None = None,
        status: EndpointStatus | None = None,
        custom_headers: dict[str, str] | None = None,
        updated_at: datetime | None = None,
    ) -> Endpoint | None:
        ts = to_iso(updated_at or utc_now())
        sets: list[str] = []
        params: list[Any] = []
        if url is not None:
            sets.append("url = ?")
            params.append(url)
        if event_types is not None:
            sets.append("event_types_json = ?")
            params.append(json.dumps(event_types))
        if description is not None:
            sets.append("description = ?")
            params.append(description)
        if status is not None:
            sets.append("status = ?")
            params.append(status.value)
        if custom_headers is not None:
            sets.append("custom_headers_json = ?")
            params.append(json.dumps(custom_headers))
        if not sets:
            return self.get_endpoint(endpoint_id)
        sets.append("updated_at = ?")
        params.append(ts)
        params.append(endpoint_id)

        with self.db.transaction(immediate=True) as conn:
            cursor = conn.execute(
                f"UPDATE endpoints SET {', '.join(sets)} WHERE id = ?",
                tuple(params),
            )
            if cursor.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM endpoints WHERE id = ?", (endpoint_id,)).fetchone()
            return _row_to_endpoint(row) if row else None

    def rotate_endpoint_secret(
        self,
        endpoint_id: str,
        new_secret: str,
        grace_expires_at: datetime | None,
        updated_at: datetime | None = None,
    ) -> Endpoint | None:
        ts = to_iso(updated_at or utc_now())
        with self.db.transaction(immediate=True) as conn:
            row = conn.execute("SELECT * FROM endpoints WHERE id = ?", (endpoint_id,)).fetchone()
            if not row:
                return None
            old_secret = row["signing_secret"] if grace_expires_at is not None else None
            conn.execute(
                """
                UPDATE endpoints
                SET signing_secret = ?,
                    previous_secret = ?,
                    previous_secret_expires_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (new_secret, old_secret, to_iso(grace_expires_at), ts, endpoint_id),
            )
            updated = conn.execute("SELECT * FROM endpoints WHERE id = ?", (endpoint_id,)).fetchone()
            return _row_to_endpoint(updated) if updated else None

    def delete_endpoint(self, endpoint_id: str) -> bool:
        with self.db.transaction(immediate=True) as conn:
            cursor = conn.execute("DELETE FROM endpoints WHERE id = ?", (endpoint_id,))
            return cursor.rowcount > 0

    # ---- Events & fan-out ----

    def get_event(self, event_id: str) -> Event | None:
        conn = self.db.get_connection()
        row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        return _row_to_event(row) if row else None

    def get_event_by_idempotency_key(self, idempotency_key: str) -> Event | None:
        conn = self.db.get_connection()
        row = conn.execute(
            "SELECT * FROM events WHERE idempotency_key = ?", (idempotency_key,)
        ).fetchone()
        return _row_to_event(row) if row else None

    def list_events(
        self,
        *,
        event_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Event]:
        conn = self.db.get_connection()
        if event_type:
            rows = conn.execute(
                """
                SELECT * FROM events
                WHERE event_type = ?
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
                """,
                (event_type, limit, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM events ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [_row_to_event(r) for r in rows]

    def create_event_with_deliveries(
        self,
        event: Event,
        deliveries: list[Delivery],
    ) -> tuple[Event, list[Delivery], bool]:
        """Atomically persist an event and its fan-out deliveries.

        Returns ``(stored_event, deliveries, created)``.
        If ``idempotency_key`` already exists, returns ``(existing_event, existing_deliveries, False)``.
        """
        with self.db.transaction(immediate=True) as conn:
            if event.idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM events WHERE idempotency_key = ?",
                    (event.idempotency_key,),
                ).fetchone()
                if existing:
                    ev = _row_to_event(existing)
                    deliv_rows = conn.execute(
                        "SELECT * FROM deliveries WHERE event_id = ? ORDER BY created_at ASC",
                        (ev.id,),
                    ).fetchall()
                    return ev, [_row_to_delivery(r) for r in deliv_rows], False

            conn.execute(
                """
                INSERT INTO events (
                    id, event_type, payload_json, idempotency_key, correlation_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    event.id,
                    event.event_type,
                    event.payload_json,
                    event.idempotency_key,
                    event.correlation_id,
                    to_iso(event.created_at),
                ),
            )
            for delivery in deliveries:
                conn.execute(
                    """
                    INSERT INTO deliveries (
                        id, event_id, endpoint_id, status, attempt_count, max_attempts,
                        next_attempt_at, lease_owner, lease_expires_at,
                        last_http_status, last_error, completed_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        delivery.id,
                        delivery.event_id,
                        delivery.endpoint_id,
                        delivery.status.value,
                        delivery.attempt_count,
                        delivery.max_attempts,
                        to_iso(delivery.next_attempt_at),
                        delivery.lease_owner,
                        to_iso(delivery.lease_expires_at),
                        delivery.last_http_status,
                        delivery.last_error,
                        to_iso(delivery.completed_at),
                        to_iso(delivery.created_at),
                        to_iso(delivery.updated_at),
                    ),
                )
        return event, deliveries, True

    # ---- Deliveries & worker queue ----

    def get_delivery(self, delivery_id: str) -> Delivery | None:
        conn = self.db.get_connection()
        row = conn.execute("SELECT * FROM deliveries WHERE id = ?", (delivery_id,)).fetchone()
        return _row_to_delivery(row) if row else None

    def list_deliveries(
        self,
        *,
        status: DeliveryStatus | None = None,
        endpoint_id: str | None = None,
        event_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Delivery]:
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if endpoint_id:
            clauses.append("endpoint_id = ?")
            params.append(endpoint_id)
        if event_id:
            clauses.append("event_id = ?")
            params.append(event_id)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, offset])
        conn = self.db.get_connection()
        rows = conn.execute(
            f"SELECT * FROM deliveries {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            tuple(params),
        ).fetchall()
        return [_row_to_delivery(r) for r in rows]

    def list_attempts(self, delivery_id: str) -> list[DeliveryAttempt]:
        conn = self.db.get_connection()
        rows = conn.execute(
            """
            SELECT * FROM delivery_attempts
            WHERE delivery_id = ?
            ORDER BY attempt_number ASC
            """,
            (delivery_id,),
        ).fetchall()
        return [_row_to_attempt(r) for r in rows]

    def reclaim_expired_leases(self, now: datetime | None = None) -> int:
        """Return expired in-flight deliveries back to the retry queue."""
        current = now or utc_now()
        now_iso = to_iso(current)
        with self.db.transaction(immediate=True) as conn:
            cursor = conn.execute(
                """
                UPDATE deliveries
                SET status = CASE
                        WHEN attempt_count >= max_attempts THEN 'dead_letter'
                        ELSE 'retrying'
                    END,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    next_attempt_at = ?,
                    last_error = COALESCE(last_error, 'Worker lease expired before completion'),
                    completed_at = CASE
                        WHEN attempt_count >= max_attempts THEN ?
                        ELSE completed_at
                    END,
                    updated_at = ?
                WHERE status = 'in_flight'
                  AND lease_expires_at IS NOT NULL
                  AND lease_expires_at <= ?
                """,
                (now_iso, now_iso, now_iso, now_iso),
            )
            return cursor.rowcount

    def claim_next_delivery(
        self,
        worker_id: str,
        *,
        lease_seconds: int = 30,
        now: datetime | None = None,
    ) -> DeliveryTask | None:
        """Atomically claim one due delivery whose endpoint is active."""
        current = now or utc_now()
        now_iso = to_iso(current)
        lease_exp_iso = to_iso(current + timedelta(seconds=lease_seconds))

        with self.db.transaction(immediate=True) as conn:
            candidate = conn.execute(
                """
                SELECT d.id
                FROM deliveries d
                JOIN endpoints ep ON ep.id = d.endpoint_id
                WHERE d.status IN ('pending', 'retrying')
                  AND d.next_attempt_at <= ?
                  AND ep.status = 'active'
                ORDER BY d.next_attempt_at ASC, d.created_at ASC
                LIMIT 1
                """,
                (now_iso,),
            ).fetchone()
            if not candidate:
                return None

            delivery_id = candidate["id"]
            cursor = conn.execute(
                """
                UPDATE deliveries
                SET status = 'in_flight',
                    lease_owner = ?,
                    lease_expires_at = ?,
                    updated_at = ?
                WHERE id = ?
                  AND status IN ('pending', 'retrying')
                """,
                (worker_id, lease_exp_iso, now_iso, delivery_id),
            )
            if cursor.rowcount == 0:
                return None

            d_row = conn.execute(
                "SELECT * FROM deliveries WHERE id = ?", (delivery_id,)
            ).fetchone()
            if not d_row:
                return None
            delivery = _row_to_delivery(d_row)
            e_row = conn.execute(
                "SELECT * FROM events WHERE id = ?", (delivery.event_id,)
            ).fetchone()
            ep_row = conn.execute(
                "SELECT * FROM endpoints WHERE id = ?", (delivery.endpoint_id,)
            ).fetchone()
            if not e_row or not ep_row:
                return None
            return DeliveryTask(
                delivery=delivery,
                event=_row_to_event(e_row),
                endpoint=_row_to_endpoint(ep_row),
            )

    def defer_delivery(
        self,
        delivery_id: str,
        *,
        next_attempt_at: datetime,
        reason: str,
        now: datetime | None = None,
    ) -> None:
        """Release lease and defer delivery without consuming an attempt (e.g., open circuit)."""
        now_iso = to_iso(now or utc_now())
        with self.db.transaction(immediate=True) as conn:
            conn.execute(
                """
                UPDATE deliveries
                SET status = 'retrying',
                    next_attempt_at = ?,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    last_error = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (to_iso(next_attempt_at), reason, now_iso, delivery_id),
            )

    def transition_circuit_half_open(
        self, endpoint_id: str, *, now: datetime | None = None
    ) -> bool:
        """Atomically transition an endpoint circuit from OPEN to HALF_OPEN.

        Returns True only for the caller that won the transition (ensures a single probe).
        """
        now_iso = to_iso(now or utc_now())
        with self.db.transaction(immediate=True) as conn:
            cursor = conn.execute(
                """
                UPDATE endpoints
                SET circuit_state = 'half_open',
                    updated_at = ?
                WHERE id = ? AND circuit_state = 'open'
                """,
                (now_iso, endpoint_id),
            )
            return cursor.rowcount == 1

    def record_attempt_outcome(
        self,
        *,
        delivery_id: str,
        endpoint_id: str,
        attempt: DeliveryAttempt,
        new_status: DeliveryStatus,
        next_attempt_at: datetime,
        circuit_failure_threshold: int,
        counts_for_circuit: bool,
        now: datetime | None = None,
    ) -> None:
        """Atomically persist attempt record, update delivery status, and update circuit breaker."""
        current = now or utc_now()
        now_iso = to_iso(current)
        completed_iso = (
            now_iso if new_status in (DeliveryStatus.SUCCEEDED, DeliveryStatus.DEAD_LETTER) else None
        )

        with self.db.transaction(immediate=True) as conn:
            conn.execute(
                """
                INSERT INTO delivery_attempts (
                    id, delivery_id, attempt_number, http_status, response_body,
                    error_message, latency_ms, succeeded, attempted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attempt.id,
                    attempt.delivery_id,
                    attempt.attempt_number,
                    attempt.http_status,
                    attempt.response_body,
                    attempt.error_message,
                    attempt.latency_ms,
                    1 if attempt.succeeded else 0,
                    to_iso(attempt.attempted_at),
                ),
            )

            conn.execute(
                """
                UPDATE deliveries
                SET status = ?,
                    attempt_count = ?,
                    next_attempt_at = ?,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    last_http_status = ?,
                    last_error = ?,
                    completed_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    new_status.value,
                    attempt.attempt_number,
                    to_iso(next_attempt_at),
                    attempt.http_status,
                    attempt.error_message,
                    completed_iso,
                    now_iso,
                    delivery_id,
                ),
            )

            # Circuit breaker state update
            ep_row = conn.execute(
                "SELECT circuit_state, consecutive_failures FROM endpoints WHERE id = ?",
                (endpoint_id,),
            ).fetchone()
            if not ep_row:
                return

            if attempt.succeeded:
                conn.execute(
                    """
                    UPDATE endpoints
                    SET circuit_state = 'closed',
                        consecutive_failures = 0,
                        circuit_opened_at = NULL,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (now_iso, endpoint_id),
                )
            elif counts_for_circuit:
                failures = int(ep_row["consecutive_failures"]) + 1
                state = ep_row["circuit_state"]
                if state == CircuitState.HALF_OPEN.value or failures >= circuit_failure_threshold:
                    conn.execute(
                        """
                        UPDATE endpoints
                        SET circuit_state = 'open',
                            consecutive_failures = ?,
                            circuit_opened_at = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (failures, now_iso, now_iso, endpoint_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE endpoints
                        SET consecutive_failures = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (failures, now_iso, endpoint_id),
                    )

    def replay_delivery(
        self, delivery_id: str, *, extra_attempts: int | None = None, now: datetime | None = None
    ) -> Delivery | None:
        """Reset a dead-letter (or failed) delivery back to pending for redelivery."""
        current = now or utc_now()
        now_iso = to_iso(current)
        with self.db.transaction(immediate=True) as conn:
            row = conn.execute(
                "SELECT * FROM deliveries WHERE id = ?", (delivery_id,)
            ).fetchone()
            if not row:
                return None
            if row["status"] == DeliveryStatus.IN_FLIGHT.value:
                return _row_to_delivery(row)
            current_attempts = int(row["attempt_count"])
            current_max = int(row["max_attempts"])
            bump = extra_attempts if extra_attempts is not None else max(1, current_max)
            new_max = max(current_max, current_attempts + bump)

            conn.execute(
                """
                UPDATE deliveries
                SET status = 'pending',
                    max_attempts = ?,
                    next_attempt_at = ?,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    completed_at = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (new_max, now_iso, now_iso, delivery_id),
            )
            updated = conn.execute(
                "SELECT * FROM deliveries WHERE id = ?", (delivery_id,)
            ).fetchone()
            return _row_to_delivery(updated) if updated else None

    def replay_dlq(
        self,
        *,
        endpoint_id: str | None = None,
        event_id: str | None = None,
        limit: int = 100,
        now: datetime | None = None,
    ) -> list[str]:
        """Bulk-replay dead-letter deliveries matching optional filters."""
        clauses = ["status = 'dead_letter'"]
        params: list[Any] = []
        if endpoint_id:
            clauses.append("endpoint_id = ?")
            params.append(endpoint_id)
        if event_id:
            clauses.append("event_id = ?")
            params.append(event_id)
        params.append(limit)

        conn = self.db.get_connection()
        rows = conn.execute(
            f"SELECT id FROM deliveries WHERE {' AND '.join(clauses)} "
            "ORDER BY updated_at ASC LIMIT ?",
            tuple(params),
        ).fetchall()

        replayed_ids: list[str] = []
        for row in rows:
            res = self.replay_delivery(row["id"], now=now)
            if res is not None:
                replayed_ids.append(res.id)
        return replayed_ids

    # ---- Metrics ----

    def collect_metrics(self) -> dict[str, Any]:
        """Collect operational metrics across endpoints, events, deliveries, and attempts."""
        conn = self.db.get_connection()

        endpoint_counts = {
            row["status"]: int(row["cnt"])
            for row in conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM endpoints GROUP BY status"
            ).fetchall()
        }
        circuit_counts = {
            row["circuit_state"]: int(row["cnt"])
            for row in conn.execute(
                "SELECT circuit_state, COUNT(*) AS cnt FROM endpoints GROUP BY circuit_state"
            ).fetchall()
        }
        delivery_counts = {
            row["status"]: int(row["cnt"])
            for row in conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM deliveries GROUP BY status"
            ).fetchall()
        }
        event_total = int(conn.execute("SELECT COUNT(*) AS cnt FROM events").fetchone()["cnt"])
        attempt_stats = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN succeeded = 1 THEN 1 ELSE 0 END), 0) AS succeeded,
                COALESCE(SUM(CASE WHEN succeeded = 0 THEN 1 ELSE 0 END), 0) AS failed,
                COALESCE(AVG(latency_ms), 0.0) AS avg_latency_ms
            FROM delivery_attempts
            """
        ).fetchone()

        return {
            "endpoints": {
                "active": endpoint_counts.get("active", 0),
                "disabled": endpoint_counts.get("disabled", 0),
                "circuits_closed": circuit_counts.get("closed", 0),
                "circuits_open": circuit_counts.get("open", 0),
                "circuits_half_open": circuit_counts.get("half_open", 0),
            },
            "events_total": event_total,
            "deliveries": {
                "pending": delivery_counts.get("pending", 0),
                "in_flight": delivery_counts.get("in_flight", 0),
                "retrying": delivery_counts.get("retrying", 0),
                "succeeded": delivery_counts.get("succeeded", 0),
                "dead_letter": delivery_counts.get("dead_letter", 0),
            },
            "attempts": {
                "total": int(attempt_stats["total"]) if attempt_stats else 0,
                "succeeded": int(attempt_stats["succeeded"]) if attempt_stats else 0,
                "failed": int(attempt_stats["failed"]) if attempt_stats else 0,
                "avg_latency_ms": round(float(attempt_stats["avg_latency_ms"] or 0.0), 2),
            },
        }
