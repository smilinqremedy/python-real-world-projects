"""Security primitives: HMAC signing/verification, SSRF protection, and header sanitization."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import socket
import time
from typing import Iterable, Sequence
from urllib.parse import urlsplit

from .exceptions import SecurityError, ValidationError

SIGNATURE_HEADER = "X-Webhook-Signature"
RESERVED_HEADERS = frozenset(
    {
        "host",
        "content-length",
        "content-type",
        "transfer-encoding",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "upgrade",
        "user-agent",
        "x-webhook-id",
        "x-webhook-event",
        "x-webhook-attempt",
        "x-webhook-timestamp",
        "x-webhook-signature",
        "x-correlation-id",
    }
)


def generate_signing_secret() -> str:
    """Generate a cryptographically strong webhook signing secret."""
    return f"whsec_{secrets.token_urlsafe(32)}"


def compute_signature(secret: str, timestamp: int, payload: bytes | str) -> str:
    """Compute hex-encoded HMAC-SHA256 signature over ``{timestamp}.{payload}``."""
    body = payload.encode("utf-8") if isinstance(payload, str) else payload
    signed_content = f"{timestamp}.".encode("utf-8") + body
    return hmac.new(secret.encode("utf-8"), signed_content, hashlib.sha256).hexdigest()


def build_signature_header(
    secrets_list: Sequence[str],
    payload: bytes | str,
    *,
    timestamp: int | None = None,
) -> tuple[str, int]:
    """Build ``X-Webhook-Signature`` header supporting multiple active secrets for rotation."""
    if not secrets_list:
        raise ValidationError("At least one signing secret is required")
    ts = int(time.time()) if timestamp is None else int(timestamp)
    parts = [f"t={ts}"]
    for secret in secrets_list:
        parts.append(f"v1={compute_signature(secret, ts, payload)}")
    return ",".join(parts), ts


def verify_signature(
    header_value: str,
    payload: bytes | str,
    secret: str,
    *,
    tolerance_seconds: int = 300,
    now: int | None = None,
) -> bool:
    """Verify an ``X-Webhook-Signature`` header with constant-time comparison and replay check.

    Returns True if at least one ``v1`` signature matches and the timestamp is within tolerance.
    """
    if not header_value or not secret:
        return False

    timestamp: int | None = None
    signatures: list[str] = []
    for item in header_value.split(","):
        item = item.strip()
        if "=" not in item:
            continue
        key, val = item.split("=", 1)
        key = key.strip()
        val = val.strip()
        if key == "t":
            if timestamp is not None:
                return False
            try:
                timestamp = int(val)
            except ValueError:
                return False
        elif key == "v1" and val:
            signatures.append(val)

    if timestamp is None or not signatures:
        return False

    current_ts = int(time.time()) if now is None else int(now)
    if tolerance_seconds >= 0 and abs(current_ts - timestamp) > tolerance_seconds:
        return False

    expected = compute_signature(secret, timestamp, payload)
    return any(hmac.compare_digest(expected, candidate) for candidate in signatures)


def constant_time_equals(expected: str, provided: str) -> bool:
    """Constant-time string comparison for API keys and secrets."""
    return hmac.compare_digest(expected.encode("utf-8"), provided.encode("utf-8"))


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if an IP address is unsafe for outbound webhook delivery."""
    # Unwrap IPv4-mapped IPv6 addresses (e.g., ::ffff:127.0.0.1)
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return (
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def resolve_and_validate_url(
    url: str,
    *,
    allow_http: bool = False,
    allow_private_urls: bool = False,
    resolve_dns: bool = True,
) -> tuple[str, list[str]]:
    """Validate a webhook target URL and guard against SSRF attacks.

    Returns ``(normalized_url, resolved_ips)``.
    Raises ``ValidationError`` for malformed URLs or ``SecurityError`` for disallowed targets.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValidationError("URL must be a non-empty string")
    raw = url.strip()
    if any(ch in raw for ch in ("\r", "\n", "\x00")):
        raise ValidationError("URL contains illegal control characters")

    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    allowed_schemes = {"https", "http"} if allow_http else {"https"}
    if scheme not in allowed_schemes:
        allowed_desc = "http or https" if allow_http else "https"
        raise SecurityError(f"URL scheme {scheme!r} is not allowed; expected {allowed_desc}")

    if not parsed.hostname:
        raise ValidationError("URL must include a valid hostname")

    if parsed.username is not None or parsed.password is not None:
        raise SecurityError("URLs with embedded credentials are not allowed")

    hostname = parsed.hostname.lower().strip(".")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValidationError("URL contains an invalid port") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValidationError(f"URL port out of range: {port}")

    if not allow_private_urls and hostname in {"localhost", "localhost.localdomain"}:
        raise SecurityError(f"Target host {hostname!r} is blocked by SSRF policy")

    resolved_ips: list[str] = []
    # Check if hostname is already an IP literal
    ip_literal: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    try:
        ip_literal = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if not allow_private_urls and _is_disallowed_ip(ip_literal):
            raise SecurityError(f"Target IP {ip_literal} is blocked by SSRF policy")
        resolved_ips.append(str(ip_literal))
    elif resolve_dns:
        target_port = port or (443 if scheme == "https" else 80)
        try:
            addr_info = socket.getaddrinfo(hostname, target_port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise SecurityError(f"Unable to resolve target host {hostname!r}") from exc

        seen: set[str] = set()
        for info in addr_info:
            ip_str = info[4][0]
            if ip_str in seen:
                continue
            seen.add(ip_str)
            try:
                ip_obj = ipaddress.ip_address(ip_str)
            except ValueError:
                continue
            if not allow_private_urls and _is_disallowed_ip(ip_obj):
                raise SecurityError(
                    f"Target host {hostname!r} resolves to disallowed IP {ip_obj}"
                )
            resolved_ips.append(str(ip_obj))

        if not resolved_ips:
            raise SecurityError(f"Target host {hostname!r} did not resolve to any IP address")

    return raw, resolved_ips


def validate_custom_headers(headers: dict[str, str] | None) -> dict[str, str]:
    """Validate user-supplied custom webhook headers against injection and overrides."""
    if headers is None:
        return {}
    if not isinstance(headers, dict):
        raise ValidationError("custom_headers must be a JSON object of string key/value pairs")
    if len(headers) > 20:
        raise ValidationError("custom_headers cannot contain more than 20 entries")

    cleaned: dict[str, str] = {}
    for key, value in headers.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValidationError("custom_headers keys and values must be strings")
        k = key.strip()
        v = value.strip()
        if not k:
            raise ValidationError("Header name cannot be empty")
        if len(k) > 64 or len(v) > 512:
            raise ValidationError(f"Header {k!r} exceeds maximum allowed length")
        if any(ch in k or ch in v for ch in ("\r", "\n", "\x00")):
            raise ValidationError(f"Header {k!r} contains illegal control characters")
        if k.lower() in RESERVED_HEADERS:
            raise ValidationError(f"Header {k!r} is reserved and cannot be overridden")
        if not all(ch.isalnum() or ch in "-_" for ch in k):
            raise ValidationError(f"Header name {k!r} contains invalid characters")
        cleaned[k] = v
    return cleaned


def extract_api_key(headers: Iterable[tuple[str, str]]) -> str:
    """Extract an API key from ``Authorization: Bearer <key>`` or ``X-API-Key: <key>``."""
    api_key = ""
    for name, value in headers:
        lower = name.lower()
        if lower == "x-api-key" and value.strip():
            return value.strip()
        if lower == "authorization":
            parts = value.strip().split(None, 1)
            if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
                api_key = parts[1].strip()
    return api_key
