"""Tests for HMAC signing, verification, secret rotation, SSRF guard, and header sanitization."""

from __future__ import annotations

import pytest

from webhook_engine.exceptions import SecurityError, ValidationError
from webhook_engine.security import (
    build_signature_header,
    constant_time_equals,
    extract_api_key,
    generate_signing_secret,
    resolve_and_validate_url,
    validate_custom_headers,
    verify_signature,
)


def test_signature_roundtrip_and_tamper_detection() -> None:
    secret = generate_signing_secret()
    assert secret.startswith("whsec_")
    payload = '{"order_id":"ord_123","amount":49.99}'
    header, ts = build_signature_header([secret], payload, timestamp=1_700_000_000)

    assert verify_signature(header, payload, secret, tolerance_seconds=300, now=1_700_000_100)
    # Tampered payload fails
    assert not verify_signature(
        header, payload.replace("49.99", "0.01"), secret, tolerance_seconds=300, now=1_700_000_100
    )
    # Wrong secret fails
    assert not verify_signature(
        header, payload, "whsec_wrong", tolerance_seconds=300, now=1_700_000_100
    )
    # Replay outside tolerance window fails
    assert not verify_signature(
        header, payload, secret, tolerance_seconds=300, now=ts + 301
    )
    # Malformed headers fail cleanly
    assert not verify_signature("invalid", payload, secret, now=ts)
    assert not verify_signature("t=notanint,v1=abc", payload, secret, now=ts)
    # Duplicate timestamp rejected
    assert not verify_signature(f"t={ts},{header}", payload, secret, now=ts)


def test_dual_secret_rotation_signature_header() -> None:
    new_secret = generate_signing_secret()
    old_secret = generate_signing_secret()
    payload = '{"event":"ok"}'
    header, ts = build_signature_header([new_secret, old_secret], payload, timestamp=1_700_000_000)

    assert verify_signature(header, payload, new_secret, now=ts)
    assert verify_signature(header, payload, old_secret, now=ts)
    assert not verify_signature(header, payload, generate_signing_secret(), now=ts)


@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://example.com/hook",  # HTTP disallowed by default
        "https://localhost/hook",
        "https://127.0.0.1/hook",
        "https://10.0.0.1/internal",
        "https://100.64.0.1/cgnat",
        "https://172.16.0.5/internal",
        "https://192.168.1.10/router",
        "https://169.254.169.254/latest/meta-data/",
        "https://[::1]/hook",
        "https://[::ffff:127.0.0.1]/hook",
        "https://0.0.0.0/hook",
        "https://user:pass@93.184.216.34/hook",
        "ftp://93.184.216.34/hook",
    ],
)
def test_ssrf_guard_blocks_unsafe_urls(blocked_url: str) -> None:
    with pytest.raises(SecurityError):
        resolve_and_validate_url(blocked_url, allow_http=False, allow_private_urls=False)


def test_ssrf_guard_allows_public_ip_and_dev_loopback() -> None:
    url, ips = resolve_and_validate_url(
        "https://93.184.216.34/webhooks", allow_http=False, allow_private_urls=False
    )
    assert url == "https://93.184.216.34/webhooks"
    assert ips == ["93.184.216.34"]

    url2, ips2 = resolve_and_validate_url(
        "http://127.0.0.1:8080/hook", allow_http=True, allow_private_urls=True
    )
    assert url2 == "http://127.0.0.1:8080/hook"
    assert ips2 == ["127.0.0.1"]


def test_validate_custom_headers_blocks_injection_and_reserved() -> None:
    cleaned = validate_custom_headers({"X-Custom-Tenant": "acme", "X-Env": "prod"})
    assert cleaned == {"X-Custom-Tenant": "acme", "X-Env": "prod"}

    with pytest.raises(ValidationError, match="reserved"):
        validate_custom_headers({"X-Webhook-Signature": "spoof"})
    with pytest.raises(ValidationError, match="reserved"):
        validate_custom_headers({"Host": "evil.com"})
    with pytest.raises(ValidationError, match="control characters"):
        validate_custom_headers({"X-Test": "ok\r\nInjected: bad"})
    with pytest.raises(ValidationError, match="invalid characters"):
        validate_custom_headers({"Bad Header": "value"})


def test_api_key_extraction_and_constant_time_equals() -> None:
    assert extract_api_key([("Authorization", "Bearer my-token")]) == "my-token"
    assert extract_api_key([("X-API-Key", "direct-key")]) == "direct-key"
    assert extract_api_key([("Content-Type", "application/json")]) == ""
    assert constant_time_equals("abc123", "abc123")
    assert not constant_time_equals("abc123", "abc124")
