"""Concurrent background delivery worker pool with circuit breaker, backoff, and lease reaping."""

from __future__ import annotations

import logging
import os
import threading
import uuid
from datetime import datetime, timedelta

from .config import Settings
from .logging_config import correlation_id_var
from .models import (
    CircuitState,
    DeliveryAttempt,
    DeliveryStatus,
    DeliveryTask,
    utc_now,
)
from .repository import WebhookRepository
from .retry import compute_backoff_seconds, is_retryable_status, is_success_status, parse_retry_after
from .security import SIGNATURE_HEADER, build_signature_header
from .transport import HttpTransport, SafeHttpTransport

logger = logging.getLogger(__name__)


class DeliveryWorkerPool:
    """Processes queued webhook deliveries concurrently with fault isolation."""

    def __init__(
        self,
        settings: Settings,
        repo: WebhookRepository,
        transport: HttpTransport | None = None,
        *,
        worker_prefix: str | None = None,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.transport = transport or SafeHttpTransport(
            allow_http=settings.allow_http,
            allow_private_urls=settings.allow_private_urls,
            max_response_bytes=settings.max_response_bytes,
            user_agent=settings.user_agent,
        )
        self._worker_prefix = worker_prefix or f"worker-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._processed_count = 0

    @property
    def is_running(self) -> bool:
        return any(t.is_alive() for t in self._threads)

    @property
    def processed_count(self) -> int:
        with self._lock:
            return self._processed_count

    def start(self) -> None:
        """Launch worker threads and lease reaper thread."""
        if self.is_running:
            return
        self._stop_event.clear()
        self._threads = []

        reaper = threading.Thread(
            target=self._reaper_loop,
            name=f"{self._worker_prefix}-reaper",
            daemon=True,
        )
        reaper.start()
        self._threads.append(reaper)

        for idx in range(self.settings.worker_concurrency):
            worker_id = f"{self._worker_prefix}-{idx}"
            thread = threading.Thread(
                target=self._worker_loop,
                args=(worker_id,),
                name=worker_id,
                daemon=True,
            )
            thread.start()
            self._threads.append(thread)

        logger.info(
            "Started delivery worker pool",
            extra={"concurrency": self.settings.worker_concurrency, "worker_prefix": self._worker_prefix},
        )

    def stop(self, timeout: float = 10.0) -> None:
        """Signal workers to stop and wait for in-flight deliveries to finish."""
        self._stop_event.set()
        for thread in self._threads:
            thread.join(timeout=timeout)
        self._threads.clear()
        logger.info("Stopped delivery worker pool", extra={"worker_prefix": self._worker_prefix})

    def drain_once(self, *, max_tasks: int = 1000, now: datetime | None = None) -> int:
        """Synchronously reap expired leases and process currently due deliveries once."""
        self.repo.reclaim_expired_leases(now=now)
        processed = 0
        worker_id = f"{self._worker_prefix}-sync"
        while processed < max_tasks:
            did_work = self.process_one(worker_id, now=now)
            if not did_work:
                break
            processed += 1
        return processed

    def process_one(self, worker_id: str, *, now: datetime | None = None) -> bool:
        """Claim and execute a single due delivery. Returns True if a task was claimed."""
        current_time = now or utc_now()
        task = self.repo.claim_next_delivery(
            worker_id,
            lease_seconds=self.settings.lease_seconds,
            now=current_time,
        )
        if task is None:
            return False

        self._execute_task(task, now=current_time)
        with self._lock:
            self._processed_count += 1
        return True

    def _reaper_loop(self) -> None:
        interval = max(1.0, min(self.settings.lease_seconds / 2.0, 15.0))
        while not self._stop_event.is_set():
            try:
                reclaimed = self.repo.reclaim_expired_leases()
                if reclaimed > 0:
                    logger.warning(
                        "Reclaimed expired in-flight delivery leases",
                        extra={"reclaimed_count": reclaimed},
                    )
            except Exception:
                logger.exception("Error while reclaiming expired delivery leases")
            self._stop_event.wait(interval)

    def _worker_loop(self, worker_id: str) -> None:
        while not self._stop_event.is_set():
            try:
                did_work = self.process_one(worker_id)
                if not did_work:
                    self._stop_event.wait(self.settings.worker_poll_interval_seconds)
            except Exception:
                logger.exception("Unexpected error in delivery worker", extra={"worker_id": worker_id})
                self._stop_event.wait(self.settings.worker_poll_interval_seconds)

    def _execute_task(self, task: DeliveryTask, *, now: datetime | None = None) -> None:
        current = now or utc_now()
        delivery = task.delivery
        event = task.event
        endpoint = task.endpoint

        token = correlation_id_var.set(event.correlation_id or event.id)
        try:
            # Circuit breaker check
            if endpoint.circuit_state == CircuitState.OPEN:
                opened_at = endpoint.circuit_opened_at or current
                resume_at = opened_at + timedelta(seconds=self.settings.cb_cooldown_seconds)
                if current < resume_at:
                    self.repo.defer_delivery(
                        delivery.id,
                        next_attempt_at=resume_at,
                        reason="Deferred: endpoint circuit breaker is OPEN",
                        now=current,
                    )
                    logger.warning(
                        "Deferred delivery due to open circuit breaker",
                        extra={
                            "delivery_id": delivery.id,
                            "endpoint_id": endpoint.id,
                            "resume_at": resume_at.isoformat(),
                        },
                    )
                    return
                # Cooldown expired: allow only the single worker that wins the atomic transition to probe
                won_probe = self.repo.transition_circuit_half_open(endpoint.id, now=current)
                if not won_probe:
                    retry_at = current + timedelta(seconds=5.0)
                    self.repo.defer_delivery(
                        delivery.id,
                        next_attempt_at=retry_at,
                        reason="Deferred: endpoint circuit breaker probe already in progress",
                        now=current,
                    )
                    logger.info(
                        "Deferred delivery while half-open circuit probe is in progress",
                        extra={"endpoint_id": endpoint.id, "delivery_id": delivery.id},
                    )
                    return
                logger.info(
                    "Circuit breaker transitioned to HALF_OPEN for probe",
                    extra={"endpoint_id": endpoint.id, "delivery_id": delivery.id},
                )

            attempt_number = delivery.attempt_count + 1
            body_bytes = event.payload_json.encode("utf-8")
            secrets_list = endpoint.active_secrets(now=current)
            signature_header, timestamp = build_signature_header(
                secrets_list,
                body_bytes,
                timestamp=int(current.timestamp()),
            )

            headers = dict(endpoint.custom_headers)
            headers.update(
                {
                    "X-Webhook-ID": delivery.id,
                    "X-Webhook-Event": event.event_type,
                    "X-Webhook-Attempt": str(attempt_number),
                    "X-Webhook-Timestamp": str(timestamp),
                    SIGNATURE_HEADER: signature_header,
                    "X-Correlation-ID": event.correlation_id or event.id,
                }
            )

            result = self.transport.post(
                endpoint.url,
                body_bytes,
                headers,
                timeout=self.settings.request_timeout_seconds,
            )

            succeeded = is_success_status(result.status_code)
            next_attempt_at = current
            counts_for_circuit = False

            if succeeded:
                new_status = DeliveryStatus.SUCCEEDED
                error_message = None
            elif result.status_code is None and not result.retryable_error:
                # Blocked by SSRF / URL validation policy at delivery time
                new_status = DeliveryStatus.DEAD_LETTER
                error_message = result.error_message or "Blocked by URL policy"
                counts_for_circuit = False
            elif is_retryable_status(result.status_code):
                counts_for_circuit = True
                error_message = (
                    result.error_message
                    or f"Retryable HTTP status {result.status_code}"
                )
                if attempt_number >= delivery.max_attempts:
                    new_status = DeliveryStatus.DEAD_LETTER
                else:
                    new_status = DeliveryStatus.RETRYING
                    retry_after = parse_retry_after(
                        result.headers.get("retry-after"), now=current
                    )
                    delay_seconds = compute_backoff_seconds(
                        attempt_number,
                        base_seconds=self.settings.backoff_base_seconds,
                        max_seconds=self.settings.backoff_max_seconds,
                        jitter_ratio=self.settings.jitter_ratio,
                        retry_after_seconds=retry_after,
                    )
                    next_attempt_at = current + timedelta(seconds=delay_seconds)
            else:
                # Non-retryable 3xx redirect or 4xx client error (except 408/425/429)
                new_status = DeliveryStatus.DEAD_LETTER
                error_message = (
                    result.error_message
                    or f"Non-retryable HTTP status {result.status_code}"
                )
                counts_for_circuit = False

            response_snippet = (
                result.response_body[: self.settings.max_response_bytes]
                if result.response_body
                else None
            )
            attempt = DeliveryAttempt(
                id=f"att_{uuid.uuid4().hex}",
                delivery_id=delivery.id,
                attempt_number=attempt_number,
                http_status=result.status_code,
                response_body=response_snippet,
                error_message=error_message,
                latency_ms=result.latency_ms,
                succeeded=succeeded,
                attempted_at=current,
            )

            self.repo.record_attempt_outcome(
                delivery_id=delivery.id,
                endpoint_id=endpoint.id,
                attempt=attempt,
                new_status=new_status,
                next_attempt_at=next_attempt_at,
                circuit_failure_threshold=self.settings.cb_failure_threshold,
                counts_for_circuit=counts_for_circuit,
                now=current,
            )

            log_fn = logger.info if succeeded else logger.warning
            log_fn(
                "Webhook delivery attempt finished",
                extra={
                    "delivery_id": delivery.id,
                    "event_id": event.id,
                    "endpoint_id": endpoint.id,
                    "attempt_number": attempt_number,
                    "http_status": result.status_code,
                    "latency_ms": result.latency_ms,
                    "outcome": new_status.value,
                    "error": error_message,
                },
            )
        finally:
            correlation_id_var.reset(token)
