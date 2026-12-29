"""Tests for the SQLite repository: atomic claiming, lease reaping, DLQ replay, and metrics."""

from __future__ import annotations

from datetime import timedelta

from webhook_engine.models import DeliveryStatus, utc_now
from webhook_engine.repository import WebhookRepository
from webhook_engine.service import WebhookService


def test_atomic_claim_prevents_double_claiming(
    service: WebhookService, repo: WebhookRepository
) -> None:
    service.create_endpoint(url="http://127.0.0.1:9001/hook", event_types=["order.*"])
    _event, deliveries, _created = service.publish_event(
        event_type="order.created", payload={"id": 1}
    )
    assert len(deliveries) == 1

    first = repo.claim_next_delivery("worker-a", lease_seconds=30)
    second = repo.claim_next_delivery("worker-b", lease_seconds=30)
    assert first is not None
    assert first.delivery.id == deliveries[0].id
    assert first.delivery.status == DeliveryStatus.IN_FLIGHT
    assert second is None


def test_expired_lease_is_reclaimed(service: WebhookService, repo: WebhookRepository) -> None:
    service.create_endpoint(url="http://127.0.0.1:9001/hook", event_types=["*"])
    _event, deliveries, _created = service.publish_event(
        event_type="invoice.paid", payload={"amount": 100}
    )
    t0 = utc_now()
    claimed = repo.claim_next_delivery("crashed-worker", lease_seconds=10, now=t0)
    assert claimed is not None

    # Before expiry: nothing reclaimed
    assert repo.reclaim_expired_leases(now=t0 + timedelta(seconds=5)) == 0
    # After expiry: returned to retrying queue
    assert repo.reclaim_expired_leases(now=t0 + timedelta(seconds=15)) == 1
    refreshed = repo.get_delivery(deliveries[0].id)
    assert refreshed is not None
    assert refreshed.status == DeliveryStatus.RETRYING
    assert refreshed.lease_owner is None


def test_metrics_counts_and_disabled_endpoint_not_claimed(
    service: WebhookService, repo: WebhookRepository
) -> None:
    ep = service.create_endpoint(url="http://127.0.0.1:9001/hook", event_types=["*"])
    service.publish_event(event_type="user.created", payload={"user_id": "u_1"})
    service.update_endpoint(ep.id, status="disabled")

    assert repo.claim_next_delivery("w1") is None
    metrics = repo.collect_metrics()
    assert metrics["endpoints"]["disabled"] == 1
    assert metrics["events_total"] == 1
    assert metrics["deliveries"]["pending"] == 1


def test_transition_circuit_half_open_is_single_winner(
    service: WebhookService, repo: WebhookRepository
) -> None:
    ep = service.create_endpoint(url="http://127.0.0.1:9001/hook", event_types=["*"])
    t0 = utc_now()
    # Force endpoint into OPEN state
    with repo.db.transaction(immediate=True) as conn:
        conn.execute(
            "UPDATE endpoints SET circuit_state = 'open', circuit_opened_at = ? WHERE id = ?",
            (t0.isoformat(), ep.id),
        )

    assert repo.transition_circuit_half_open(ep.id, now=t0) is True
    assert repo.transition_circuit_half_open(ep.id, now=t0) is False
