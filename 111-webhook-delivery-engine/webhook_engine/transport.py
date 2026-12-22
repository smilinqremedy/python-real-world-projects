"""Outbound HTTP transport with SSRF re-validation, no redirects, and bounded response reads."""

from __future__ import annotations

import http.client
import socket
import ssl
import time
from typing import Protocol
from urllib.parse import urlsplit

from .exceptions import SecurityError, ValidationError
from .models import HttpResult
from .security import resolve_and_validate_url


class HttpTransport(Protocol):
    """Protocol allowing clean dependency injection in tests."""

    def post(
        self,
        url: str,
        body: bytes,
        headers: dict[str, str],
        *,
        timeout: float,
    ) -> HttpResult: ...


class SafeHttpTransport:
    """Production outbound HTTP client built on stdlib ``http.client``.

    Security properties:
    - Re-validates URL scheme, credentials, and resolved IP addresses before every request.
    - Never follows HTTP redirects (prevents redirect-based SSRF bypasses).
    - Reads at most ``max_response_bytes`` to bound memory consumption.
    - Enforces TLS certificate verification using system trust roots.
    """

    def __init__(
        self,
        *,
        allow_http: bool = False,
        allow_private_urls: bool = False,
        max_response_bytes: int = 4096,
        user_agent: str = "WebhookDeliveryEngine/1.0",
    ) -> None:
        self.allow_http = allow_http
        self.allow_private_urls = allow_private_urls
        self.max_response_bytes = max_response_bytes
        self.user_agent = user_agent
        self._ssl_context = ssl.create_default_context()

    def post(
        self,
        url: str,
        body: bytes,
        headers: dict[str, str],
        *,
        timeout: float,
    ) -> HttpResult:
        start = time.monotonic()
        try:
            normalized_url, _resolved_ips = resolve_and_validate_url(
                url,
                allow_http=self.allow_http,
                allow_private_urls=self.allow_private_urls,
                resolve_dns=True,
            )
        except (SecurityError, ValidationError) as exc:
            latency_ms = int((time.monotonic() - start) * 1000)
            return HttpResult(
                status_code=None,
                error_message=f"Blocked by URL policy: {exc.message}",
                latency_ms=latency_ms,
                retryable_error=False,
            )

        parsed = urlsplit(normalized_url)
        scheme = parsed.scheme.lower()
        host = parsed.hostname or ""
        port = parsed.port or (443 if scheme == "https" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        request_headers = {
            "User-Agent": self.user_agent,
            "Content-Type": "application/json; charset=utf-8",
            "Content-Length": str(len(body)),
            "Connection": "close",
            **headers,
        }

        conn: http.client.HTTPConnection | None = None
        try:
            if scheme == "https":
                conn = http.client.HTTPSConnection(
                    host, port, timeout=timeout, context=self._ssl_context
                )
            else:
                conn = http.client.HTTPConnection(host, port, timeout=timeout)

            conn.request("POST", path, body=body, headers=request_headers)
            response = conn.getresponse()
            raw_snippet = response.read(self.max_response_bytes)
            snippet = raw_snippet.decode("utf-8", errors="replace")
            resp_headers = {k.lower(): v for k, v in response.getheaders()}
            latency_ms = int((time.monotonic() - start) * 1000)
            return HttpResult(
                status_code=response.status,
                response_body=snippet,
                headers=resp_headers,
                latency_ms=latency_ms,
                retryable_error=False,
            )
        except (socket.timeout, TimeoutError):
            latency_ms = int((time.monotonic() - start) * 1000)
            return HttpResult(
                status_code=None,
                error_message=f"Request timed out after {timeout:.1f}s",
                latency_ms=latency_ms,
                retryable_error=True,
            )
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            latency_ms = int((time.monotonic() - start) * 1000)
            return HttpResult(
                status_code=None,
                error_message=f"Transport error: {exc.__class__.__name__}: {exc}",
                latency_ms=latency_ms,
                retryable_error=True,
            )
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass
