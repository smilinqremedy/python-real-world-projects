"""Production-minded REST API server using Python standard library ThreadingHTTPServer."""

from __future__ import annotations

import json
import logging
import re
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .config import Settings
from .exceptions import (
    AuthenticationError,
    ConfigurationError,
    NotFoundError,
    PayloadTooLargeError,
    ValidationError,
    WebhookEngineError,
)
from .logging_config import correlation_id_var
from .security import constant_time_equals, extract_api_key
from .service import WebhookService
from .worker import DeliveryWorkerPool

logger = logging.getLogger(__name__)

_CORRELATION_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")
_ENDPOINT_ITEM_RE = re.compile(r"^/api/v1/endpoints/([A-Za-z0-9_-]+)$")
_ENDPOINT_ROTATE_RE = re.compile(r"^/api/v1/endpoints/([A-Za-z0-9_-]+)/rotate-secret$")
_EVENT_ITEM_RE = re.compile(r"^/api/v1/events/([A-Za-z0-9_-]+)$")
_DELIVERY_ITEM_RE = re.compile(r"^/api/v1/deliveries/([A-Za-z0-9_-]+)$")
_DELIVERY_REPLAY_RE = re.compile(r"^/api/v1/deliveries/([A-Za-z0-9_-]+)/replay$")


def format_prometheus_metrics(metrics: dict[str, Any], worker_running: bool) -> str:
    """Render metrics dictionary in Prometheus text exposition format."""
    ep = metrics["endpoints"]
    dlv = metrics["deliveries"]
    att = metrics["attempts"]
    lines = [
        "# HELP webhook_worker_up Whether the embedded delivery worker is running (1=up, 0=down).",
        "# TYPE webhook_worker_up gauge",
        f"webhook_worker_up {1 if worker_running else 0}",
        "# HELP webhook_endpoints_total Number of registered endpoints by status.",
        "# TYPE webhook_endpoints_total gauge",
        f'webhook_endpoints_total{{status="active"}} {ep["active"]}',
        f'webhook_endpoints_total{{status="disabled"}} {ep["disabled"]}',
        "# HELP webhook_circuit_breakers_total Number of endpoint circuit breakers by state.",
        "# TYPE webhook_circuit_breakers_total gauge",
        f'webhook_circuit_breakers_total{{state="closed"}} {ep["circuits_closed"]}',
        f'webhook_circuit_breakers_total{{state="open"}} {ep["circuits_open"]}',
        f'webhook_circuit_breakers_total{{state="half_open"}} {ep["circuits_half_open"]}',
        "# HELP webhook_events_total Total ingested events.",
        "# TYPE webhook_events_total counter",
        f'webhook_events_total {metrics["events_total"]}',
        "# HELP webhook_deliveries_total Number of deliveries by status.",
        "# TYPE webhook_deliveries_total gauge",
        f'webhook_deliveries_total{{status="pending"}} {dlv["pending"]}',
        f'webhook_deliveries_total{{status="in_flight"}} {dlv["in_flight"]}',
        f'webhook_deliveries_total{{status="retrying"}} {dlv["retrying"]}',
        f'webhook_deliveries_total{{status="succeeded"}} {dlv["succeeded"]}',
        f'webhook_deliveries_total{{status="dead_letter"}} {dlv["dead_letter"]}',
        "# HELP webhook_attempts_total Total delivery attempts by outcome.",
        "# TYPE webhook_attempts_total counter",
        f'webhook_attempts_total{{outcome="succeeded"}} {att["succeeded"]}',
        f'webhook_attempts_total{{outcome="failed"}} {att["failed"]}',
        "# HELP webhook_attempt_latency_avg_ms Mean delivery attempt latency in milliseconds.",
        "# TYPE webhook_attempt_latency_avg_ms gauge",
        f'webhook_attempt_latency_avg_ms {att["avg_latency_ms"]}',
    ]
    return "\n".join(lines) + "\n"


def _parse_int_param(query: dict[str, list[str]], name: str, default: int) -> int:
    raw = query.get(name, [None])[0]
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValidationError(f"Query parameter {name!r} must be an integer") from exc


class WebhookHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer holding injected application dependencies."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        service: WebhookService,
        settings: Settings,
        worker: DeliveryWorkerPool | None = None,
    ) -> None:
        if not settings.api_key and not settings.allow_unauthenticated:
            raise ConfigurationError(
                "API server requires WEBHOOK_API_KEY (or WEBHOOK_ALLOW_UNAUTHENTICATED=true "
                "for local development only)."
            )
        self.service = service
        self.settings = settings
        self.worker = worker
        super().__init__(server_address, WebhookRequestHandler)


class WebhookRequestHandler(BaseHTTPRequestHandler):
    """HTTP request router and handler for the webhook delivery REST API."""

    protocol_version = "HTTP/1.1"
    server: WebhookHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Suppress default stderr access logs in favor of structured logging.
        return

    def _send_json(self, status_code: int, payload: Any, *, correlation_id: str) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Correlation-ID", correlation_id)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_text(
        self, status_code: int, text: str, content_type: str, *, correlation_id: str
    ) -> None:
        body = text.encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Correlation-ID", correlation_id)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_empty(self, status_code: int, *, correlation_id: str) -> None:
        self.send_response(status_code)
        self.send_header("Content-Length", "0")
        self.send_header("X-Correlation-ID", correlation_id)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()

    def _require_auth(self) -> None:
        settings = self.server.settings
        if not settings.api_key and settings.allow_unauthenticated:
            return
        provided = extract_api_key(self.headers.items())
        if not provided or not constant_time_equals(settings.api_key, provided):
            raise AuthenticationError("Missing or invalid API key")

    def _read_json_body(self, *, required: bool = True) -> dict[str, Any]:
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            if not required:
                return {}
            raise ValidationError("Content-Length header is required")
        try:
            content_length = int(length_header)
        except ValueError as exc:
            raise ValidationError("Invalid Content-Length header") from exc
        if content_length < 0:
            raise ValidationError("Content-Length must be non-negative")

        max_request_bytes = self.server.settings.max_payload_bytes + 16_384
        if content_length > max_request_bytes:
            raise PayloadTooLargeError(
                f"Request body ({content_length} bytes) exceeds limit ({max_request_bytes} bytes)"
            )
        if content_length == 0:
            if not required:
                return {}
            raise ValidationError("Request body must be a JSON object")

        raw = self.rfile.read(content_length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError(f"Malformed JSON body: {exc}") from exc
        if not isinstance(data, dict):
            raise ValidationError("Request body must be a JSON object")
        return data

    def _dispatch(self, method: str) -> None:
        raw_cid = self.headers.get("X-Correlation-ID", "").strip()
        cid = raw_cid if _CORRELATION_ID_RE.match(raw_cid) else f"req_{uuid.uuid4().hex}"
        token = correlation_id_var.set(cid)

        parsed = urlsplit(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)

        try:
            self._route(method, path, query, cid)
        except WebhookEngineError as exc:
            logger.warning(
                "API request error",
                extra={"method": method, "path": path, "status": exc.status_code, "error": exc.message},
            )
            self._send_json(
                exc.status_code,
                {"error": {"code": exc.error_code, "message": exc.message, "details": exc.details}},
                correlation_id=cid,
            )
        except Exception:
            logger.exception("Unhandled API exception", extra={"method": method, "path": path})
            self._send_json(
                500,
                {"error": {"code": "internal_error", "message": "An unexpected error occurred"}},
                correlation_id=cid,
            )
        finally:
            correlation_id_var.reset(token)

    def _route(
        self, method: str, path: str, query: dict[str, list[str]], cid: str
    ) -> None:
        svc = self.server.service
        worker_running = self.server.worker.is_running if self.server.worker else False

        # Public liveness probe
        if method == "GET" and path == "/health":
            health = svc.health_check()
            health["worker_running"] = worker_running
            code = 200 if health["status"] == "ok" else 503
            self._send_json(code, health, correlation_id=cid)
            return

        # Protected metrics endpoint
        if method == "GET" and path == "/metrics":
            self._require_auth()
            metrics = svc.get_metrics()
            fmt = (query.get("format", [""])[0]).lower()
            accept = self.headers.get("Accept", "").lower()
            if fmt == "prometheus" or "text/plain" in accept:
                text = format_prometheus_metrics(metrics, worker_running)
                self._send_text(
                    200, text, "text/plain; version=0.0.4; charset=utf-8", correlation_id=cid
                )
            else:
                metrics["worker_running"] = worker_running
                self._send_json(200, metrics, correlation_id=cid)
            return

        # All /api/v1/* routes require auth
        if not path.startswith("/api/v1/"):
            raise NotFoundError(f"Route {method} {path} not found")
        self._require_auth()

        # Endpoints collection
        if path == "/api/v1/endpoints":
            if method == "POST":
                body = self._read_json_body()
                if "url" not in body or "event_types" not in body:
                    raise ValidationError("Fields 'url' and 'event_types' are required")
                endpoint = svc.create_endpoint(
                    url=body["url"],
                    event_types=body["event_types"],
                    description=body.get("description", ""),
                    custom_headers=body.get("custom_headers"),
                )
                self._send_json(201, endpoint.to_dict(include_secret=True), correlation_id=cid)
                return
            if method == "GET":
                endpoints = svc.list_endpoints(
                    status=query.get("status", [None])[0],
                    limit=_parse_int_param(query, "limit", 50),
                    offset=_parse_int_param(query, "offset", 0),
                )
                self._send_json(
                    200,
                    {"data": [ep.to_dict(include_secret=False) for ep in endpoints]},
                    correlation_id=cid,
                )
                return

        # Endpoint rotate secret
        match = _ENDPOINT_ROTATE_RE.match(path)
        if match and method == "POST":
            body = self._read_json_body(required=False)
            grace = body.get("grace_seconds")
            if grace is not None and (not isinstance(grace, int) or isinstance(grace, bool)):
                raise ValidationError("grace_seconds must be an integer")
            endpoint = svc.rotate_endpoint_secret(match.group(1), grace_seconds=grace)
            self._send_json(200, endpoint.to_dict(include_secret=True), correlation_id=cid)
            return

        # Endpoint item
        match = _ENDPOINT_ITEM_RE.match(path)
        if match:
            endpoint_id = match.group(1)
            if method == "GET":
                endpoint = svc.get_endpoint(endpoint_id)
                self._send_json(200, endpoint.to_dict(include_secret=False), correlation_id=cid)
                return
            if method == "PATCH":
                body = self._read_json_body()
                endpoint = svc.update_endpoint(
                    endpoint_id,
                    url=body.get("url"),
                    event_types=body.get("event_types"),
                    description=body.get("description"),
                    status=body.get("status"),
                    custom_headers=body.get("custom_headers"),
                )
                self._send_json(200, endpoint.to_dict(include_secret=False), correlation_id=cid)
                return
            if method == "DELETE":
                svc.delete_endpoint(endpoint_id)
                self._send_empty(204, correlation_id=cid)
                return

        # Events collection
        if path == "/api/v1/events":
            if method == "POST":
                body = self._read_json_body()
                if "event_type" not in body or "payload" not in body:
                    raise ValidationError("Fields 'event_type' and 'payload' are required")
                idem_key = body.get("idempotency_key") or self.headers.get("Idempotency-Key")
                event, deliveries, created = svc.publish_event(
                    event_type=body["event_type"],
                    payload=body["payload"],
                    idempotency_key=idem_key,
                    correlation_id=cid,
                )
                status_code = 202 if created else 200
                self._send_json(
                    status_code,
                    {
                        "event": event.to_dict(),
                        "deliveries": [d.to_dict() for d in deliveries],
                        "deduplicated": not created,
                    },
                    correlation_id=cid,
                )
                return
            if method == "GET":
                events = svc.list_events(
                    event_type=query.get("event_type", [None])[0],
                    limit=_parse_int_param(query, "limit", 50),
                    offset=_parse_int_param(query, "offset", 0),
                )
                self._send_json(
                    200,
                    {"data": [e.to_dict() for e in events]},
                    correlation_id=cid,
                )
                return

        # Event item
        match = _EVENT_ITEM_RE.match(path)
        if match and method == "GET":
            event = svc.get_event(match.group(1))
            deliveries = svc.list_deliveries(event_id=event.id, limit=200)
            self._send_json(
                200,
                {"event": event.to_dict(), "deliveries": [d.to_dict() for d in deliveries]},
                correlation_id=cid,
            )
            return

        # Deliveries collection
        if path == "/api/v1/deliveries" and method == "GET":
            deliveries = svc.list_deliveries(
                status=query.get("status", [None])[0],
                endpoint_id=query.get("endpoint_id", [None])[0],
                event_id=query.get("event_id", [None])[0],
                limit=_parse_int_param(query, "limit", 50),
                offset=_parse_int_param(query, "offset", 0),
            )
            self._send_json(
                200, {"data": [d.to_dict() for d in deliveries]}, correlation_id=cid
            )
            return

        # Delivery replay
        match = _DELIVERY_REPLAY_RE.match(path)
        if match and method == "POST":
            delivery = svc.replay_delivery(match.group(1))
            self._send_json(200, delivery.to_dict(), correlation_id=cid)
            return

        # Delivery item
        match = _DELIVERY_ITEM_RE.match(path)
        if match and method == "GET":
            delivery, attempts = svc.get_delivery(match.group(1))
            self._send_json(
                200,
                {
                    "delivery": delivery.to_dict(),
                    "attempts": [a.to_dict() for a in attempts],
                },
                correlation_id=cid,
            )
            return

        # Dead-letter queue
        if path == "/api/v1/dlq" and method == "GET":
            dlq_items = svc.list_deliveries(
                status="dead_letter",
                endpoint_id=query.get("endpoint_id", [None])[0],
                event_id=query.get("event_id", [None])[0],
                limit=_parse_int_param(query, "limit", 50),
                offset=_parse_int_param(query, "offset", 0),
            )
            self._send_json(
                200, {"data": [d.to_dict() for d in dlq_items]}, correlation_id=cid
            )
            return

        if path == "/api/v1/dlq/replay" and method == "POST":
            body = self._read_json_body(required=False)
            limit = body.get("limit", 100)
            if not isinstance(limit, int) or isinstance(limit, bool):
                raise ValidationError("limit must be an integer")
            replayed_ids = svc.replay_dlq(
                endpoint_id=body.get("endpoint_id"),
                event_id=body.get("event_id"),
                limit=limit,
            )
            self._send_json(
                200,
                {"replayed_count": len(replayed_ids), "delivery_ids": replayed_ids},
                correlation_id=cid,
            )
            return

        raise NotFoundError(f"Route {method} {path} not found")

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PATCH(self) -> None:  # noqa: N802
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")
