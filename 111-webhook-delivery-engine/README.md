# Reliable Outbound Webhook Delivery Engine

A production-minded, self-hosted **outbound webhook delivery and event bus engine** built with Python 3.10+ (zero third-party runtime dependencies). It handles event ingestion, wildcard subscription fan-out, HMAC-SHA256 signing with secret rotation, SSRF protection, persistent SQLite queuing with worker leases, exponential backoff with jitter, per-endpoint circuit breakers, dead-letter queue (DLQ) replay, structured JSON logging, Prometheus metrics, a REST API, and an operational CLI.

---

## Problem Statement

Sending webhooks with naive synchronous `POST` requests fails in real production environments:

- **Lost events** when customer endpoints experience downtime, timeouts, or `5xx`/`429` responses.
- **Amplified outages** when workers continuously hammer failing endpoints instead of backing off.
- **Spoofing and replay attacks** when payloads are unsigned or lack timestamp verification.
- **SSRF vulnerabilities** when user-supplied callback URLs can target `localhost`, private RFC 1918 networks, link-local cloud metadata services (`169.254.169.254`), or redirect to internal hosts.
- **Duplicate deliveries** when upstream producers retry event publication without idempotency keys.

This engine solves all of these problems in a single, cleanly architected, portable Python package.

---

## Architecture

```
                         ┌───────────────────────────────┐
  Producer / Admin ─────►│   REST API (ThreadingHTTP)    │
  CLI Operators    ─────►│   or CLI (argparse)           │
                         └───────────────┬───────────────┘
                                         │ Bearer / X-API-Key auth
                                         │ Correlation IDs & JSON errors
                         ┌───────────────▼───────────────┐
                         │        WebhookService         │
                         │  Validation • SSRF Guard      │
                         │  Idempotency • Event Fan-Out  │
                         └───────────────┬───────────────┘
                                         │
                         ┌───────────────▼───────────────┐
                         │     WebhookRepository         │
                         │  SQLite (WAL, FK, Migrations) │
                         │  Atomic Lease Claiming        │
                         │  Circuit Breaker & DLQ State  │
                         └───────────────▲───────────────┘
                                         │
                         ┌───────────────┴───────────────┐
                         │      DeliveryWorkerPool       │
                         │  Lease Reaper • Backoff       │
                         │  Jitter • Retry-After         │
                         │  HMAC-SHA256 Signing          │
                         └───────────────┬───────────────┘
                                         │ SafeHttpTransport (no redirects,
                                         │ SSRF re-validation, size caps)
                                         ▼
                              Customer Webhook Receivers
```

### Key Architectural Decisions

- **Separation of Concerns**: Strict layering across `config`, `security`, `validation`, `retry`, `database`, `repository`, `transport`, `service`, `worker`, `api`, and `cli`.
- **Zero Runtime Dependencies**: Runs solely on the Python standard library (`sqlite3`, `http.client`, `http.server`, `hmac`, `hashlib`, `ipaddress`, `ssl`, `threading`, `argparse`, `json`, `logging`). Only `pytest` is used for testing.
- **Atomic Queue Claiming**: SQLite `BEGIN IMMEDIATE` transactions with worker leases (`lease_owner`, `lease_expires_at`) prevent double-claiming across threads/processes. A background reaper automatically returns expired leases from crashed workers.
- **Defense-in-Depth Security**:
  - **SSRF Guard**: Enforces `https://` by default, blocks embedded credentials, resolves DNS, and blocks loopback, RFC 1918 private, link-local (`169.254.169.254`), multicast, reserved, unspecified, and IPv4-mapped IPv6 addresses—both at registration time and immediately before dispatch.
  - **No Redirect Following**: Uses `http.client` directly so `3xx` responses are never automatically followed to internal addresses.
  - **Constant-Time Auth & Signing**: `hmac.compare_digest` for API keys and webhook signatures.
  - **Secret Masking & Redaction**: Full signing secrets are only returned once on creation and rotation; list/detail APIs return masked previews, and JSON logs automatically redact sensitive keys.
  - **Production Config Guard**: When `WEBHOOK_ENV=production`, startup refuses insecure settings (`WEBHOOK_ALLOW_HTTP`, `WEBHOOK_ALLOW_PRIVATE_URLS`, `WEBHOOK_ALLOW_UNAUTHENTICATED`, or weak/missing `WEBHOOK_API_KEY`).

---

## Project Structure

```text
111-webhook-delivery-engine/
├── .env.example                 # Environment variable template
├── .gitignore
├── README.md
├── pyproject.toml               # Project & pytest configuration
├── requirements.txt             # Dev/test dependency (pytest); zero runtime deps
├── main.py                      # Executable CLI/API entry point
├── webhook_engine/
│   ├── __init__.py
│   ├── api.py                   # REST API (ThreadingHTTPServer) + Prometheus metrics
│   ├── cli.py                   # Operational CLI (serve, worker, run-once, dlq, verify...)
│   ├── config.py                # Env-driven Settings dataclass + validation + .env loader
│   ├── database.py              # Thread-safe SQLite manager (WAL, foreign keys, migrations)
│   ├── exceptions.py            # Domain exception hierarchy with HTTP status mapping
│   ├── logging_config.py        # Structured JSON / text logging + redaction + correlation IDs
│   ├── models.py                # Dataclasses, enums, timestamp & secret masking helpers
│   ├── repository.py            # Persistence, atomic claiming, circuit breaker, DLQ, metrics
│   ├── retry.py                 # Exponential backoff, jitter, Retry-After parser
│   ├── security.py              # HMAC signing/verification, SSRF guard, header sanitization
│   ├── service.py               # Application service layer
│   ├── transport.py             # Safe outbound HTTP client (no redirects, bounded reads)
│   ├── validation.py            # Event type, wildcard pattern, payload, pagination validation
│   └── worker.py                # Concurrent delivery worker pool + lease reaper
└── tests/
    ├── conftest.py              # Fixtures including ephemeral local HTTP webhook receiver
    ├── test_api.py              # Full REST API tests (auth, CRUD, DLQ, metrics)
    ├── test_cli.py              # CLI workflow tests
    ├── test_config_and_logging.py
    ├── test_repository.py       # Atomic claiming & lease reaping tests
    ├── test_security.py         # HMAC signing, rotation, SSRF & header injection tests
    ├── test_service.py          # Endpoint lifecycle, idempotency, fan-out tests
    ├── test_validation_and_retry.py
    └── test_worker_integration.py # End-to-end delivery, retry, 4xx/3xx DLQ, circuit breaker
```

---

## Requirements

- **Python 3.10+**
- **pytest 8.0+** (for running the automated test suite)

---

## Installation & Setup

```bash
cd 111-webhook-delivery-engine

# Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate   # On Windows: .venv\Scripts\activate

# Install test dependency (runtime uses standard library only)
pip install -r requirements.txt

# Copy environment template
cp .env.example .env

# Generate a secure API key and set WEBHOOK_API_KEY in .env
python3 main.py generate-key

# Initialize the SQLite database schema
python3 main.py init-db
```

---

## Running Locally

### 1. Start the API Server + Embedded Background Worker

For local development with HTTP callback endpoints on `localhost`:

```bash
export WEBHOOK_API_KEY="$(python3 main.py generate-key)"
export WEBHOOK_ALLOW_HTTP=true
export WEBHOOK_ALLOW_PRIVATE_URLS=true
export WEBHOOK_LOG_FORMAT=text

python3 main.py serve --host 127.0.0.1 --port 8080
```

You can also run the API and workers as separate processes:

```bash
# Terminal 1: API only
python3 main.py serve --no-worker

# Terminal 2: Standalone worker pool
python3 main.py worker
```

### 2. Quick CLI Workflow

```bash
# Register an endpoint (returns full signing secret once)
python3 main.py endpoints add \
  --url https://example.com/webhooks \
  --event "order.*" \
  --description "Orders service"

# Publish an event (supports idempotency keys)
python3 main.py events publish \
  --type order.created \
  --payload '{"order_id":"ord_1001","amount":79.95}' \
  --idempotency-key order-1001-created

# Drain currently due deliveries once (useful for cron or smoke tests)
python3 main.py run-once

# Inspect deliveries, DLQ, and metrics
python3 main.py deliveries list
python3 main.py dlq list
python3 main.py dlq replay
python3 main.py metrics
```

---

## REST API Reference

All `/api/v1/*` and `/metrics` endpoints require either:
- `Authorization: Bearer <WEBHOOK_API_KEY>`
- `X-API-Key: <WEBHOOK_API_KEY>`

`GET /health` is public for load balancer liveness probes.

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Liveness & database connectivity check |
| `GET` | `/metrics` | Operational metrics (JSON, or Prometheus text with `?format=prometheus`) |
| `POST` | `/api/v1/endpoints` | Register an endpoint (returns full `signing_secret` once) |
| `GET` | `/api/v1/endpoints` | List endpoints (secrets masked; filter with `?status=active\|disabled`) |
| `GET` | `/api/v1/endpoints/{id}` | Get endpoint details (secret masked) |
| `PATCH` | `/api/v1/endpoints/{id}` | Update URL, event patterns, description, status, or custom headers |
| `DELETE` | `/api/v1/endpoints/{id}` | Delete an endpoint and cascade its deliveries |
| `POST` | `/api/v1/endpoints/{id}/rotate-secret` | Rotate signing secret with optional `grace_seconds` overlap |
| `POST` | `/api/v1/events` | Publish an event (`202` created, `200` if deduplicated by idempotency key) |
| `GET` | `/api/v1/events` | List ingested events (filter with `?event_type=`) |
| `GET` | `/api/v1/events/{id}` | Get event and its fan-out deliveries |
| `GET` | `/api/v1/deliveries` | List deliveries (`?status=`, `?endpoint_id=`, `?event_id=`) |
| `GET` | `/api/v1/deliveries/{id}` | Get delivery with full attempt history |
| `POST` | `/api/v1/deliveries/{id}/replay` | Replay a failed/DLQ delivery |
| `GET` | `/api/v1/dlq` | List dead-letter deliveries |
| `POST` | `/api/v1/dlq/replay` | Bulk-replay dead-letter deliveries (optional `endpoint_id`, `event_id`, `limit`) |

### Example `curl` Flow

```bash
export API="http://127.0.0.1:8080"
export KEY="your-api-key"

# 1. Register endpoint
curl -sS -X POST "$API/api/v1/endpoints" \
  -H "X-API-Key: $KEY" \
  -H "Content-Type: application/json" \
  -d '{"url":"http://127.0.0.1:9000/hook","event_types":["order.*"]}'

# 2. Publish event
curl -sS -X POST "$API/api/v1/events" \
  -H "X-API-Key: $KEY" \
  -H "Content-Type: application/json" \
  -d '{"event_type":"order.paid","payload":{"order_id":"ord_1"},"idempotency_key":"evt-1"}'

# 3. Prometheus metrics
curl -sS -H "X-API-Key: $KEY" "$API/metrics?format=prometheus"
```

---

## Verifying Webhook Signatures (Receiver Side)

Every outgoing delivery includes:
- `X-Webhook-ID`: Unique delivery ID
- `X-Webhook-Event`: Event type (e.g., `order.created`)
- `X-Webhook-Attempt`: 1-based attempt number
- `X-Webhook-Timestamp`: Unix timestamp used in signature
- `X-Webhook-Signature`: `t=<timestamp>,v1=<hex>[,v1=<previous_secret_hex>]`
- `X-Correlation-ID`: Request correlation ID for distributed tracing

The HMAC-SHA256 digest is computed over `f"{timestamp}.{raw_body}"`. You can verify signatures using the CLI:

```bash
python3 main.py verify \
  --signature "t=1700000000,v1=..." \
  --secret "whsec_..." \
  --payload '{"order_id":"ord_1"}'
```

Or in Python:

```python
from webhook_engine.security import verify_signature

is_valid = verify_signature(
    header_value=request.headers["X-Webhook-Signature"],
    payload=raw_request_body,
    secret=ENDPOINT_SIGNING_SECRET,
    tolerance_seconds=300,
)
```

During secret rotation grace periods, `X-Webhook-Signature` carries **both** the new and previous `v1` signatures so receivers can migrate with zero downtime.

---

## Configuration Reference

| Variable | Default | Description |
|---|---|---|
| `WEBHOOK_DB_PATH` | `data/webhook_engine.db` | SQLite database file path |
| `WEBHOOK_HOST` | `127.0.0.1` | API server bind host |
| `WEBHOOK_PORT` | `8080` | API server bind port |
| `WEBHOOK_ENV` | `development` | `development`, `staging`, `production`, or `test` |
| `WEBHOOK_API_KEY` | *(empty)* | Required API key (`>=16` chars in production) |
| `WEBHOOK_ALLOW_UNAUTHENTICATED` | `false` | Allow unauthenticated API access (forbidden in production) |
| `WEBHOOK_ALLOW_HTTP` | `false` | Allow `http://` callback URLs (forbidden in production) |
| `WEBHOOK_ALLOW_PRIVATE_URLS` | `false` | Allow loopback/private/link-local IPs (forbidden in production) |
| `WEBHOOK_SIGNATURE_TOLERANCE_SECONDS` | `300` | Replay window for signature verification |
| `WEBHOOK_SECRET_ROTATION_GRACE_SECONDS` | `86400` | Dual-signing overlap window after rotation |
| `WEBHOOK_MAX_PAYLOAD_BYTES` | `262144` | Max event JSON payload size (256 KB) |
| `WEBHOOK_MAX_RESPONSE_BYTES` | `4096` | Max stored receiver response snippet (4 KB) |
| `WEBHOOK_WORKER_CONCURRENCY` | `4` | Number of concurrent worker threads |
| `WEBHOOK_WORKER_POLL_INTERVAL_SECONDS` | `1.0` | Idle queue polling interval |
| `WEBHOOK_LEASE_SECONDS` | `30` | Worker lease timeout before reclamation |
| `WEBHOOK_REQUEST_TIMEOUT_SECONDS` | `10.0` | Outbound HTTP request timeout |
| `WEBHOOK_MAX_ATTEMPTS` | `5` | Max attempts before dead-lettering |
| `WEBHOOK_BACKOFF_BASE_SECONDS` | `5.0` | Initial exponential backoff base delay |
| `WEBHOOK_BACKOFF_MAX_SECONDS` | `3600.0` | Max retry delay cap |
| `WEBHOOK_JITTER_RATIO` | `0.25` | Symmetric jitter ratio (`0.0`–`1.0`) |
| `WEBHOOK_CB_FAILURE_THRESHOLD` | `5` | Consecutive failures to open circuit breaker |
| `WEBHOOK_CB_COOLDOWN_SECONDS` | `60.0` | Cooldown before `HALF_OPEN` probe |
| `WEBHOOK_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `WEBHOOK_LOG_FORMAT` | `json` | `json` or `text` |

---

## Running Tests

```bash
pytest
```

The test suite covers:
- Environment configuration parsing, validation, `.env` loading, and production safety guards
- Structured JSON logging, correlation IDs, and secret redaction
- HMAC-SHA256 signing, tamper detection, replay rejection, and dual-secret rotation
- SSRF guardrails (loopback, RFC 1918, cloud metadata, IPv6-mapped IPv4, embedded credentials, schemes)
- Header injection and reserved header override protection
- Event type validation, wildcard matching, payload size limits, and idempotency keys
- Retry classification, exponential backoff with jitter, and `Retry-After` parsing
- SQLite atomic delivery claiming and expired lease reclamation
- End-to-end HTTP delivery against a real local receiver server (signing, retries, `4xx`/`3xx` immediate DLQ, no redirect following, circuit breaker open/defer/half-open/close recovery, DLQ replay)
- Full REST API workflow (auth, CRUD, secret masking, idempotent ingestion, metrics JSON & Prometheus)
- CLI subcommands (`generate-key`, `verify`, `init-db`, `endpoints`, `events`, `run-once`, `metrics`)
