"""Shared pytest fixtures for the Webhook Delivery Engine test suite."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from webhook_engine.config import Settings
from webhook_engine.database import Database
from webhook_engine.repository import WebhookRepository
from webhook_engine.service import WebhookService


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    """Test settings allowing local loopback HTTP receivers."""
    return Settings(
        db_path=str(tmp_path / "test_webhooks.db"),
        env="test",
        api_key="test-secret-api-key-123456",
        allow_http=True,
        allow_private_urls=True,
        max_attempts=3,
        backoff_base_seconds=0.1,
        backoff_max_seconds=2.0,
        jitter_ratio=0.0,
        cb_failure_threshold=2,
        cb_cooldown_seconds=60.0,
        worker_concurrency=2,
        worker_poll_interval_seconds=0.05,
        request_timeout_seconds=3.0,
        log_level="WARNING",
        log_format="json",
    )


@pytest.fixture()
def db(settings: Settings) -> Database:
    database = Database(settings.db_path)
    database.migrate()
    yield database
    database.close()


@pytest.fixture()
def repo(db: Database) -> WebhookRepository:
    return WebhookRepository(db)


@pytest.fixture()
def service(settings: Settings, db: Database, repo: WebhookRepository) -> WebhookService:
    return WebhookService(settings, db, repo, resolve_dns=False)


class ReceiverState:
    """Mutable configuration and captured requests for the local test receiver server."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict[str, Any]] = []
        self.responses: list[tuple[int, dict[str, str], bytes]] = []
        self.default_status = 200
        self.default_body = b'{"ok":true}'

    def enqueue(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
        with self.lock:
            self.responses.append((status, headers or {}, body))

    def pop_response(self) -> tuple[int, dict[str, str], bytes]:
        with self.lock:
            if self.responses:
                return self.responses.pop(0)
            return self.default_status, {}, self.default_body

    def record(self, path: str, headers: dict[str, str], body: bytes) -> None:
        with self.lock:
            self.requests.append(
                {
                    "path": path,
                    "headers": {k.lower(): v for k, v in headers.items()},
                    "raw_body": body,
                    "json": json.loads(body.decode("utf-8")) if body else None,
                }
            )


@pytest.fixture()
def webhook_receiver() -> tuple[str, ReceiverState]:
    """Spin up an ephemeral local HTTP server to capture real outbound webhook deliveries."""
    state = ReceiverState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length > 0 else b""
            state.record(self.path, dict(self.headers.items()), body)
            status, extra_headers, resp_body = state.pop_response()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp_body)))
            for k, v in extra_headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(resp_body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
