"""Command-line interface for operating the Webhook Delivery Engine."""

from __future__ import annotations

import argparse
import json
import logging
import secrets
import signal
import sys
import threading
from typing import Sequence

from .api import WebhookHTTPServer
from .config import Settings, load_dotenv
from .database import Database
from .exceptions import WebhookEngineError
from .logging_config import configure_logging
from .repository import WebhookRepository
from .security import verify_signature
from .service import WebhookService
from .worker import DeliveryWorkerPool

logger = logging.getLogger(__name__)


def _print_json(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="webhook-engine",
        description="Reliable outbound webhook delivery engine with HMAC signing, "
        "SSRF protection, retries, circuit breaker, DLQ, REST API, and CLI.",
    )
    parser.add_argument(
        "--env-file",
        default=".env",
        help="Path to optional .env file (default: .env)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Initialize or migrate the SQLite database schema.")
    sub.add_parser("generate-key", help="Generate a cryptographically secure API key.")

    serve_p = sub.add_parser("serve", help="Run the REST API server and embedded delivery worker.")
    serve_p.add_argument("--host", help="Override WEBHOOK_HOST")
    serve_p.add_argument("--port", type=int, help="Override WEBHOOK_PORT")
    serve_p.add_argument("--no-worker", action="store_true", help="Run API server without workers.")

    sub.add_parser("worker", help="Run standalone background delivery worker pool.")
    sub.add_parser("run-once", help="Process all currently due deliveries once and exit.")
    sub.add_parser("metrics", help="Display current operational metrics as JSON.")

    ep_p = sub.add_parser("endpoints", help="Manage webhook endpoints.")
    ep_sub = ep_p.add_subparsers(dest="ep_cmd", required=True)

    ep_add = ep_sub.add_parser("add", help="Register a new webhook endpoint.")
    ep_add.add_argument("--url", required=True, help="Target callback URL.")
    ep_add.add_argument(
        "--event",
        dest="events",
        action="append",
        required=True,
        help="Event type pattern (repeatable, e.g. --event order.* --event user.created).",
    )
    ep_add.add_argument("--description", default="", help="Optional endpoint description.")

    ep_list = ep_sub.add_parser("list", help="List registered endpoints.")
    ep_list.add_argument("--status", choices=["active", "disabled"], help="Filter by status.")

    ep_rot = ep_sub.add_parser("rotate-secret", help="Rotate an endpoint's signing secret.")
    ep_rot.add_argument("endpoint_id", help="Endpoint ID.")
    ep_rot.add_argument("--grace-seconds", type=int, default=None, help="Overlap window in seconds.")

    ep_del = ep_sub.add_parser("delete", help="Delete a webhook endpoint.")
    ep_del.add_argument("endpoint_id", help="Endpoint ID.")

    ev_p = sub.add_parser("events", help="Publish or inspect events.")
    ev_sub = ev_p.add_subparsers(dest="ev_cmd", required=True)

    ev_pub = ev_sub.add_parser("publish", help="Publish a JSON event to matching endpoints.")
    ev_pub.add_argument("--type", dest="event_type", required=True, help="Event type (e.g. order.created).")
    ev_pub.add_argument("--payload", required=True, help="JSON object payload string.")
    ev_pub.add_argument("--idempotency-key", default=None, help="Optional idempotency key.")

    ev_list = ev_sub.add_parser("list", help="List recent events.")
    ev_list.add_argument("--type", dest="event_type", default=None, help="Filter by event type.")
    ev_list.add_argument("--limit", type=int, default=20, help="Max results.")

    dlv_p = sub.add_parser("deliveries", help="Inspect or replay deliveries.")
    dlv_sub = dlv_p.add_subparsers(dest="dlv_cmd", required=True)

    dlv_list = dlv_sub.add_parser("list", help="List deliveries.")
    dlv_list.add_argument(
        "--status",
        choices=["pending", "in_flight", "succeeded", "retrying", "dead_letter"],
        help="Filter by delivery status.",
    )
    dlv_list.add_argument("--endpoint-id", default=None, help="Filter by endpoint ID.")
    dlv_list.add_argument("--limit", type=int, default=20, help="Max results.")

    dlv_show = dlv_sub.add_parser("show", help="Show a delivery and its attempt history.")
    dlv_show.add_argument("delivery_id", help="Delivery ID.")

    dlv_replay = dlv_sub.add_parser("replay", help="Replay a failed or dead-letter delivery.")
    dlv_replay.add_argument("delivery_id", help="Delivery ID.")

    dlq_p = sub.add_parser("dlq", help="Inspect or replay dead-letter queue entries.")
    dlq_sub = dlq_p.add_subparsers(dest="dlq_cmd", required=True)

    dlq_list = dlq_sub.add_parser("list", help="List dead-letter deliveries.")
    dlq_list.add_argument("--endpoint-id", default=None, help="Filter by endpoint ID.")
    dlq_list.add_argument("--limit", type=int, default=50, help="Max results.")

    dlq_rep = dlq_sub.add_parser("replay", help="Bulk replay dead-letter deliveries.")
    dlq_rep.add_argument("--endpoint-id", default=None, help="Filter by endpoint ID.")
    dlq_rep.add_argument("--limit", type=int, default=100, help="Max deliveries to replay.")

    ver_p = sub.add_parser("verify", help="Verify an X-Webhook-Signature header locally.")
    ver_p.add_argument("--signature", required=True, help="Value of X-Webhook-Signature header.")
    ver_p.add_argument("--secret", required=True, help="Endpoint signing secret.")
    ver_p.add_argument("--payload", required=True, help="Exact raw JSON payload string.")
    ver_p.add_argument("--tolerance", type=int, default=300, help="Replay window in seconds.")

    return parser


def _init_runtime(settings: Settings) -> tuple[Database, WebhookRepository, WebhookService]:
    db = Database(settings.db_path)
    db.migrate()
    repo = WebhookRepository(db)
    service = WebhookService(settings, db, repo)
    return db, repo, service


def _run_serve(args: argparse.Namespace, settings: Settings) -> int:
    db, repo, service = _init_runtime(settings)
    host = args.host or settings.host
    port = args.port or settings.port
    worker = None if args.no_worker else DeliveryWorkerPool(settings, repo)

    server = WebhookHTTPServer((host, port), service, settings, worker=worker)
    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: object) -> None:
        logger.info("Received shutdown signal", extra={"signal": signum})
        stop_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        if worker:
            worker.start()
        logger.info(
            "Webhook Delivery Engine API listening",
            extra={"host": host, "port": port, "env": settings.env, "worker_enabled": bool(worker)},
        )
        server.serve_forever()
    finally:
        server.server_close()
        if worker:
            worker.stop()
        db.close()
    return 0


def _run_worker(settings: Settings) -> int:
    db, repo, _service = _init_runtime(settings)
    worker = DeliveryWorkerPool(settings, repo)
    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: object) -> None:
        logger.info("Received shutdown signal", extra={"signal": signum})
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        worker.start()
        while not stop_event.is_set():
            stop_event.wait(0.5)
    finally:
        worker.stop()
        db.close()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "generate-key":
            print(secrets.token_urlsafe(32))
            return 0

        if args.command == "verify":
            valid = verify_signature(
                args.signature,
                args.payload,
                args.secret,
                tolerance_seconds=args.tolerance,
            )
            _print_json({"valid": valid})
            return 0 if valid else 1

        load_dotenv(args.env_file)
        settings = Settings.from_env()
        configure_logging(settings.log_level, settings.log_format)

        if args.command == "init-db":
            db = Database(settings.db_path)
            version = db.migrate()
            db.close()
            _print_json({"db_path": settings.db_path, "schema_version": version})
            return 0

        if args.command == "serve":
            return _run_serve(args, settings)

        if args.command == "worker":
            return _run_worker(settings)

        db, repo, service = _init_runtime(settings)
        try:
            if args.command == "run-once":
                worker = DeliveryWorkerPool(settings, repo)
                count = worker.drain_once()
                _print_json({"processed_deliveries": count})
                return 0

            if args.command == "metrics":
                _print_json(service.get_metrics())
                return 0

            if args.command == "endpoints":
                if args.ep_cmd == "add":
                    ep = service.create_endpoint(
                        url=args.url, event_types=args.events, description=args.description
                    )
                    _print_json(ep.to_dict(include_secret=True))
                elif args.ep_cmd == "list":
                    eps = service.list_endpoints(status=args.status)
                    _print_json([ep.to_dict(include_secret=False) for ep in eps])
                elif args.ep_cmd == "rotate-secret":
                    ep = service.rotate_endpoint_secret(
                        args.endpoint_id, grace_seconds=args.grace_seconds
                    )
                    _print_json(ep.to_dict(include_secret=True))
                elif args.ep_cmd == "delete":
                    service.delete_endpoint(args.endpoint_id)
                    _print_json({"deleted": args.endpoint_id})
                return 0

            if args.command == "events":
                if args.ev_cmd == "publish":
                    try:
                        payload = json.loads(args.payload)
                    except json.JSONDecodeError as exc:
                        print(f"Error: invalid JSON payload: {exc}", file=sys.stderr)
                        return 2
                    event, deliveries, created = service.publish_event(
                        event_type=args.event_type,
                        payload=payload,
                        idempotency_key=args.idempotency_key,
                    )
                    _print_json(
                        {
                            "event": event.to_dict(),
                            "deliveries": [d.to_dict() for d in deliveries],
                            "deduplicated": not created,
                        }
                    )
                elif args.ev_cmd == "list":
                    events = service.list_events(event_type=args.event_type, limit=args.limit)
                    _print_json([e.to_dict() for e in events])
                return 0

            if args.command == "deliveries":
                if args.dlv_cmd == "list":
                    items = service.list_deliveries(
                        status=args.status,
                        endpoint_id=args.endpoint_id,
                        limit=args.limit,
                    )
                    _print_json([d.to_dict() for d in items])
                elif args.dlv_cmd == "show":
                    delivery, attempts = service.get_delivery(args.delivery_id)
                    _print_json(
                        {
                            "delivery": delivery.to_dict(),
                            "attempts": [a.to_dict() for a in attempts],
                        }
                    )
                elif args.dlv_cmd == "replay":
                    delivery = service.replay_delivery(args.delivery_id)
                    _print_json(delivery.to_dict())
                return 0

            if args.command == "dlq":
                if args.dlq_cmd == "list":
                    items = service.list_deliveries(
                        status="dead_letter",
                        endpoint_id=args.endpoint_id,
                        limit=args.limit,
                    )
                    _print_json([d.to_dict() for d in items])
                elif args.dlq_cmd == "replay":
                    ids = service.replay_dlq(endpoint_id=args.endpoint_id, limit=args.limit)
                    _print_json({"replayed_count": len(ids), "delivery_ids": ids})
                return 0

            return 0
        finally:
            db.close()

    except WebhookEngineError as exc:
        print(f"Error [{exc.error_code}]: {exc.message}", file=sys.stderr)
        return 1
