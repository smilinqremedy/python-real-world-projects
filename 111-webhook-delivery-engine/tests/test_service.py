"""Tests for application service layer: endpoints, secret rotation, idempotent events, DLQ."""

from __future__ import annotations

import pytest

from webhook_engine.exceptions import ConflictError, NotFoundError, SecurityError
from webhook_engine.service import WebhookService


def test_endpoint_lifecycle_and_secret_rotation(service: WebhookService) -> None:
    ep = service.create_endpoint(
        url="https://93.184.216.34/webhook",
        event_types=["order.*"],
        description="Orders consumer",
        custom_headers={"X-Tenant": "acme"},
    )
    assert ep.signing_secret.startswith("whsec_")
    masked = ep.to_dict(include_secret=False)
    assert "signing_secret" not in masked
    assert masked["signing_secret_preview"].startswith("whsec_")

    updated = service.update_endpoint(ep.id, description="Updated consumer", status="disabled")
    assert updated.description == "Updated consumer"
    assert updated.status.value == "disabled"

    rotated = service.rotate_endpoint_secret(ep.id, grace_seconds=3600)
    assert rotated.signing_secret != ep.signing_secret
    assert rotated.previous_secret == ep.signing_secret
    assert len(rotated.active_secrets()) == 2

    service.delete_endpoint(ep.id)
    with pytest.raises(NotFoundError):
        service.get_endpoint(ep.id)


def test_idempotent_event_ingestion_and_fanout(service: WebhookService) -> None:
    ep1 = service.create_endpoint(url="https://93.184.216.34/a", event_types=["order.*"])
    ep2 = service.create_endpoint(url="https://93.184.216.34/b", event_types=["*"])
    service.create_endpoint(url="https://93.184.216.34/c", event_types=["user.*"])

    ev1, dlvs1, created1 = service.publish_event(
        event_type="order.created",
        payload={"order_id": "o1"},
        idempotency_key="idem-order-1",
    )
    assert created1 is True
    assert {d.endpoint_id for d in dlvs1} == {ep1.id, ep2.id}

    ev2, dlvs2, created2 = service.publish_event(
        event_type="order.created",
        payload={"order_id": "o1"},
        idempotency_key="idem-order-1",
    )
    assert created2 is False
    assert ev2.id == ev1.id
    assert len(dlvs2) == 2


def test_create_endpoint_rejects_ssrf_when_restricted(db, repo, tmp_path) -> None:
    from webhook_engine.config import Settings

    strict_settings = Settings(db_path=str(tmp_path / "strict.db"), allow_http=False, allow_private_urls=False)
    strict_svc = WebhookService(strict_settings, db, repo, resolve_dns=False)
    with pytest.raises(SecurityError):
        strict_svc.create_endpoint(url="http://127.0.0.1:8080/hook", event_types=["*"])


def test_replay_in_flight_delivery_raises_conflict(service: WebhookService, repo) -> None:
    service.create_endpoint(url="https://93.184.216.34/a", event_types=["*"])
    _ev, dlvs, _ = service.publish_event(event_type="ping.sent", payload={"ok": True})
    repo.claim_next_delivery("worker-1", lease_seconds=60)
    with pytest.raises(ConflictError):
        service.replay_delivery(dlvs[0].id)
