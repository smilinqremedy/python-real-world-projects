"""End-to-end integration tests against a real local HTTP webhook receiver."""

from __future__ import annotations

from datetime import timedelta

from webhook_engine.config import Settings
from webhook_engine.models import CircuitState, DeliveryStatus, utc_now
from webhook_engine.repository import WebhookRepository
from webhook_engine.security import verify_signature
from webhook_engine.service import WebhookService
from webhook_engine.worker import DeliveryWorkerPool


def test_successful_signed_delivery_end_to_end(
    settings: Settings,
    service: WebhookService,
    repo: WebhookRepository,
    webhook_receiver,
) -> None:
    base_url, state = webhook_receiver
    ep = service.create_endpoint(
        url=f"{base_url}/hooks/orders",
        event_types=["order.*"],
        custom_headers={"X-Tenant-ID": "tenant_42"},
    )
    event, deliveries, _ = service.publish_event(
        event_type="order.created",
        payload={"order_id": "ord_99", "total": 125.50},
        correlation_id="cid_e2e_1",
    )

    worker = DeliveryWorkerPool(settings, repo)
    processed = worker.drain_once()
    assert processed == 1
    assert len(state.requests) == 1

    req = state.requests[0]
    assert req["path"] == "/hooks/orders"
    assert req["headers"]["x-webhook-event"] == "order.created"
    assert req["headers"]["x-webhook-id"] == deliveries[0].id
    assert req["headers"]["x-webhook-attempt"] == "1"
    assert req["headers"]["x-correlation-id"] == "cid_e2e_1"
    assert req["headers"]["x-tenant-id"] == "tenant_42"
    assert verify_signature(req["headers"]["x-webhook-signature"], req["raw_body"], ep.signing_secret)

    dlv, attempts = service.get_delivery(deliveries[0].id)
    assert dlv.status == DeliveryStatus.SUCCEEDED
    assert dlv.attempt_count == 1
    assert len(attempts) == 1
    assert attempts[0].http_status == 200
    assert attempts[0].succeeded is True


def test_retry_backoff_then_succeed_with_retry_after(
    settings: Settings,
    service: WebhookService,
    repo: WebhookRepository,
    webhook_receiver,
) -> None:
    base_url, state = webhook_receiver
    state.enqueue(503, b"service unavailable")
    state.enqueue(429, b"rate limited", headers={"Retry-After": "1"})
    state.enqueue(200, b'{"accepted":true}')

    service.create_endpoint(url=f"{base_url}/hooks", event_types=["*"])
    _event, deliveries, _ = service.publish_event(event_type="job.done", payload={"id": "j1"})

    from dataclasses import replace

    retry_settings = replace(settings, cb_failure_threshold=10)
    worker = DeliveryWorkerPool(retry_settings, repo)
    t0 = utc_now()

    # Attempt 1 -> 503 -> retrying
    assert worker.drain_once(now=t0) == 1
    dlv = repo.get_delivery(deliveries[0].id)
    assert dlv is not None and dlv.status == DeliveryStatus.RETRYING
    assert dlv.attempt_count == 1

    # Attempt 2 -> 429 with Retry-After: 1s -> retrying
    t1 = t0 + timedelta(seconds=1)
    assert worker.drain_once(now=t1) == 1
    dlv = repo.get_delivery(deliveries[0].id)
    assert dlv is not None and dlv.status == DeliveryStatus.RETRYING
    assert dlv.attempt_count == 2
    assert (dlv.next_attempt_at - t1).total_seconds() >= 0.99

    # Attempt 3 -> 200 -> succeeded
    t2 = t1 + timedelta(seconds=2)
    assert worker.drain_once(now=t2) == 1
    dlv, attempts = service.get_delivery(deliveries[0].id)
    assert dlv.status == DeliveryStatus.SUCCEEDED
    assert [a.http_status for a in attempts] == [503, 429, 200]


def test_permanent_4xx_and_redirect_go_straight_to_dlq(
    settings: Settings,
    service: WebhookService,
    repo: WebhookRepository,
    webhook_receiver,
) -> None:
    base_url, state = webhook_receiver
    state.enqueue(404, b"not found")
    state.enqueue(302, b"", headers={"Location": "http://127.0.0.1:9999/secret"})

    service.create_endpoint(url=f"{base_url}/hooks", event_types=["*"])
    _e1, d1, _ = service.publish_event(event_type="a.b", payload={"n": 1})
    _e2, d2, _ = service.publish_event(event_type="a.b", payload={"n": 2})

    worker = DeliveryWorkerPool(settings, repo)
    assert worker.drain_once() == 2

    # Redirect must NOT be followed; both go immediately to dead_letter with 1 attempt
    assert len(state.requests) == 2
    assert repo.get_delivery(d1[0].id).status == DeliveryStatus.DEAD_LETTER
    assert repo.get_delivery(d1[0].id).attempt_count == 1
    assert repo.get_delivery(d2[0].id).status == DeliveryStatus.DEAD_LETTER
    assert repo.get_delivery(d2[0].id).last_http_status == 302


def test_circuit_breaker_opens_defers_and_recovers(
    settings: Settings,
    service: WebhookService,
    repo: WebhookRepository,
    webhook_receiver,
) -> None:
    base_url, state = webhook_receiver
    # Threshold in fixture is 2 consecutive failures
    state.enqueue(500, b"boom1")
    state.enqueue(500, b"boom2")
    state.enqueue(200, b"recovered")

    ep = service.create_endpoint(url=f"{base_url}/cb", event_types=["*"])
    _e1, d1, _ = service.publish_event(event_type="evt.one", payload={"n": 1})
    _e2, d2, _ = service.publish_event(event_type="evt.two", payload={"n": 2})
    _e3, d3, _ = service.publish_event(event_type="evt.three", payload={"n": 3})

    worker = DeliveryWorkerPool(settings, repo)
    t0 = utc_now()
    worker.drain_once(now=t0)

    # Only 2 HTTP calls should have been made; the 3rd was deferred because circuit opened!
    assert len(state.requests) == 2
    ep_after = repo.get_endpoint(ep.id)
    assert ep_after is not None and ep_after.circuit_state == CircuitState.OPEN
    assert repo.get_delivery(d3[0].id).attempt_count == 0
    assert "circuit breaker is OPEN" in (repo.get_delivery(d3[0].id).last_error or "")

    # After cooldown expires, probe succeeds and closes the circuit
    t_after_cooldown = t0 + timedelta(seconds=settings.cb_cooldown_seconds + 1)
    worker.drain_once(now=t_after_cooldown)
    ep_recovered = repo.get_endpoint(ep.id)
    assert ep_recovered is not None and ep_recovered.circuit_state == CircuitState.CLOSED
    assert ep_recovered.consecutive_failures == 0
    # At least one delivery succeeded after recovery
    assert repo.collect_metrics()["deliveries"]["succeeded"] >= 1
    assert repo.get_delivery(d1[0].id) is not None
    assert repo.get_delivery(d2[0].id) is not None


def test_dlq_replay_redelivers_successfully(
    settings: Settings,
    service: WebhookService,
    repo: WebhookRepository,
    webhook_receiver,
) -> None:
    base_url, state = webhook_receiver
    state.enqueue(400, b"bad schema")
    service.create_endpoint(url=f"{base_url}/hooks", event_types=["*"])
    _ev, dlvs, _ = service.publish_event(event_type="item.created", payload={"id": 1})

    worker = DeliveryWorkerPool(settings, repo)
    worker.drain_once()
    assert repo.get_delivery(dlvs[0].id).status == DeliveryStatus.DEAD_LETTER

    # Receiver fixes bug; operator replays DLQ
    state.enqueue(200, b"fixed")
    replayed_ids = service.replay_dlq()
    assert replayed_ids == [dlvs[0].id]
    worker.drain_once()

    dlv, attempts = service.get_delivery(dlvs[0].id)
    assert dlv.status == DeliveryStatus.SUCCEEDED
    assert len(attempts) == 2


def test_safe_http_transport_pins_resolved_ip(webhook_receiver) -> None:
    from unittest.mock import patch

    from webhook_engine.transport import SafeHttpTransport

    base_url, state = webhook_receiver
    port = int(base_url.rsplit(":", 1)[1])
    transport = SafeHttpTransport(allow_http=True, allow_private_urls=True)

    captured_addr: list[tuple[str, int]] = []
    import socket

    real_create_conn = socket.create_connection

    def spy_create_conn(address, *args, **kwargs):
        captured_addr.append(address)
        return real_create_conn(address, *args, **kwargs)

    with (
        patch(
            "webhook_engine.transport.resolve_and_validate_url",
            return_value=(f"http://rebind.example.test:{port}/pinned", ["127.0.0.1"]),
        ),
        patch("webhook_engine.transport.socket.create_connection", side_effect=spy_create_conn),
    ):
        result = transport.post(
            f"http://rebind.example.test:{port}/pinned",
            b'{"ok":true}',
            {},
            timeout=3.0,
        )

    assert result.status_code == 200
    assert captured_addr == [("127.0.0.1", port)]
    assert state.requests[-1]["headers"]["host"] == f"rebind.example.test:{port}"
