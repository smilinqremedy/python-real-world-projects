"""Full HTTP REST API integration tests."""

from __future__ import annotations

import http.client
import json
import threading
from typing import Any

import pytest

from webhook_engine.api import WebhookHTTPServer
from webhook_engine.config import Settings
from webhook_engine.exceptions import ConfigurationError
from webhook_engine.repository import WebhookRepository
from webhook_engine.service import WebhookService
from webhook_engine.worker import DeliveryWorkerPool


def _http_request(
    port: int,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    req_headers = dict(headers or {})
    raw_body: bytes | None = None
    if body is not None:
        raw_body = json.dumps(body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=raw_body, headers=req_headers)
    resp = conn.getresponse()
    text = resp.read().decode("utf-8")
    resp_headers = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    return resp.status, resp_headers, text


@pytest.fixture()
def api_server(settings: Settings, service: WebhookService, repo: WebhookRepository):
    worker = DeliveryWorkerPool(settings, repo)
    server = WebhookHTTPServer(("127.0.0.1", 0), service, settings, worker=worker)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield port, settings.api_key, worker
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_api_refuses_to_start_without_api_key(service: WebhookService, tmp_path) -> None:
    insecure = Settings(db_path=str(tmp_path / "x.db"), api_key="", allow_unauthenticated=False)
    with pytest.raises(ConfigurationError):
        WebhookHTTPServer(("127.0.0.1", 0), service, insecure)


def test_health_is_public_and_api_requires_auth(api_server) -> None:
    port, api_key, _worker = api_server

    status, headers, text = _http_request(port, "GET", "/health")
    assert status == 200
    assert json.loads(text)["status"] == "ok"
    assert "x-correlation-id" in headers

    # Unauthorized calls rejected
    status, _h, _t = _http_request(port, "GET", "/api/v1/endpoints")
    assert status == 401
    status, _h, _t = _http_request(port, "GET", "/metrics")
    assert status == 401
    status, _h, _t = _http_request(
        port, "GET", "/api/v1/endpoints", headers={"X-API-Key": "wrong"}
    )
    assert status == 401

    # Valid auth works
    status, _h, _t = _http_request(
        port, "GET", "/api/v1/endpoints", headers={"Authorization": f"Bearer {api_key}"}
    )
    assert status == 200


def test_api_full_workflow_and_prometheus_metrics(api_server, webhook_receiver) -> None:
    port, api_key, worker = api_server
    recv_url, state = webhook_receiver
    auth = {"X-API-Key": api_key}

    # Create endpoint (returns full signing secret once)
    status, _h, text = _http_request(
        port,
        "POST",
        "/api/v1/endpoints",
        body={
            "url": f"{recv_url}/events",
            "event_types": ["order.*"],
            "description": "Billing",
        },
        headers=auth,
    )
    assert status == 201
    created_ep = json.loads(text)
    ep_id = created_ep["id"]
    assert created_ep["signing_secret"].startswith("whsec_")

    # GET endpoint hides signing secret
    status, _h, text = _http_request(port, "GET", f"/api/v1/endpoints/{ep_id}", headers=auth)
    assert status == 200
    assert "signing_secret" not in json.loads(text)

    # Rotate secret
    status, _h, text = _http_request(
        port,
        "POST",
        f"/api/v1/endpoints/{ep_id}/rotate-secret",
        body={"grace_seconds": 600},
        headers=auth,
    )
    assert status == 200
    rotated = json.loads(text)
    assert rotated["signing_secret"] != created_ep["signing_secret"]
    assert rotated["has_previous_secret"] is True

    # Publish event (202), then duplicate idempotency key (200)
    status, _h, text = _http_request(
        port,
        "POST",
        "/api/v1/events",
        body={
            "event_type": "order.paid",
            "payload": {"order_id": "ord_7"},
            "idempotency_key": "idem-api-1",
        },
        headers=auth,
    )
    assert status == 202
    pub = json.loads(text)
    assert pub["deduplicated"] is False
    delivery_id = pub["deliveries"][0]["id"]

    status, _h, text = _http_request(
        port,
        "POST",
        "/api/v1/events",
        body={
            "event_type": "order.paid",
            "payload": {"order_id": "ord_7"},
            "idempotency_key": "idem-api-1",
        },
        headers=auth,
    )
    assert status == 200
    assert json.loads(text)["deduplicated"] is True

    # Deliver and inspect
    worker.drain_once()
    assert len(state.requests) == 1

    status, _h, text = _http_request(port, "GET", f"/api/v1/deliveries/{delivery_id}", headers=auth)
    assert status == 200
    detail = json.loads(text)
    assert detail["delivery"]["status"] == "succeeded"
    assert len(detail["attempts"]) == 1

    # Metrics JSON and Prometheus format
    status, _h, text = _http_request(port, "GET", "/metrics", headers=auth)
    assert status == 200
    assert json.loads(text)["deliveries"]["succeeded"] == 1

    status, _h, text = _http_request(port, "GET", "/metrics?format=prometheus", headers=auth)
    assert status == 200
    assert 'webhook_deliveries_total{status="succeeded"} 1' in text

    # Delete endpoint
    status, _h, _t = _http_request(port, "DELETE", f"/api/v1/endpoints/{ep_id}", headers=auth)
    assert status == 204
    status, _h, _t = _http_request(port, "GET", f"/api/v1/endpoints/{ep_id}", headers=auth)
    assert status == 404
