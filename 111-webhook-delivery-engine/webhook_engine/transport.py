"""Outbound HTTP transport with SSRF re-validation, no redirects, and bounded response reads."""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
from typing import Protocol
from urllib.parse import urlsplit

from .exceptions import SecurityError, ValidationError
from .models import HttpResult
from .security import resolve_and_validate_url


def _format_host_header(host: str, port: int, default_port: int) -> str:
    """Format an HTTP Host header, bracketing IPv6 literals and omitting default ports."""
    try:
        is_ipv6 = isinstance(ipaddress.ip_address(host), ipaddress.IPv6Address)
    except ValueError:
        is_ipv6 = False
    formatted = f"[{host}]" if is_ipv6 else host
    return formatted if port == default_port else f"{formatted}:{port}"


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection that dials a pre-validated IP to prevent DNS rebinding (TOCTOU)."""

    def __init__(
        self,
        host: str,
        port: int,
        *,
        pinned_ip: str,
        timeout: float,
    ) -> None:
        super().__init__(host, port, timeout=timeout)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        self.sock = socket.create_connection(
            (self._pinned_ip, self.port),
            self.timeout,
            self.source_address,
        )
        if self._tunnel_host:
            self._tunnel()


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection that dials a pre-validated IP while verifying TLS against ``host``."""

    def __init__(
        self,
        host: str,
        port: int,
        *,
        pinned_ip: str,
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        raw_sock = socket.create_connection(
            (self._pinned_ip, self.port),
            self.timeout,
            self.source_address,
        )
        if self._tunnel_host:
            self.sock = raw_sock
            self._tunnel()
        self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)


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
            normalized_url, resolved_ips = resolve_and_validate_url(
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

        if not resolved_ips:
            latency_ms = int((time.monotonic() - start) * 1000)
            return HttpResult(
                status_code=None,
                error_message="Blocked by URL policy: Target host did not resolve to any IP address",
                latency_ms=latency_ms,
                retryable_error=False,
            )

        parsed = urlsplit(normalized_url)
        scheme = parsed.scheme.lower()
        host = parsed.hostname or ""
        default_port = 443 if scheme == "https" else 80
        port = parsed.port or default_port
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        pinned_ip = resolved_ips[0]

        request_headers = {
            "Host": _format_host_header(host, port, default_port),
            "User-Agent": self.user_agent,
            "Content-Type": "application/json; charset=utf-8",
            "Content-Length": str(len(body)),
            "Connection": "close",
            **headers,
        }

        conn: http.client.HTTPConnection | None = None
        try:
            if scheme == "https":
                conn = _PinnedHTTPSConnection(
                    host,
                    port,
                    pinned_ip=pinned_ip,
                    timeout=timeout,
                    context=self._ssl_context,
                )
            else:
                conn = _PinnedHTTPConnection(
                    host,
                    port,
                    pinned_ip=pinned_ip,
                    timeout=timeout,
                )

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
