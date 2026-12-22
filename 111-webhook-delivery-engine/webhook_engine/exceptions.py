"""Domain exception hierarchy with HTTP status mapping metadata."""

from __future__ import annotations


class WebhookEngineError(Exception):
    """Base exception for all webhook delivery engine errors."""

    status_code: int = 500
    error_code: str = "internal_error"

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class ConfigurationError(WebhookEngineError):
    """Raised when runtime configuration is invalid or unsafe."""

    status_code = 500
    error_code = "configuration_error"


class ValidationError(WebhookEngineError):
    """Raised when client input fails validation."""

    status_code = 400
    error_code = "validation_error"


class SecurityError(WebhookEngineError):
    """Raised when a security policy (e.g., SSRF guard) blocks an operation."""

    status_code = 400
    error_code = "security_policy_violation"


class AuthenticationError(WebhookEngineError):
    """Raised when API authentication fails."""

    status_code = 401
    error_code = "unauthorized"


class NotFoundError(WebhookEngineError):
    """Raised when a requested resource does not exist."""

    status_code = 404
    error_code = "not_found"


class ConflictError(WebhookEngineError):
    """Raised on conflicting state transitions or duplicate identifiers."""

    status_code = 409
    error_code = "conflict"


class PayloadTooLargeError(WebhookEngineError):
    """Raised when an incoming payload exceeds the configured byte limit."""

    status_code = 413
    error_code = "payload_too_large"


class DatabaseError(WebhookEngineError):
    """Raised when a persistence operation fails unexpectedly."""

    status_code = 500
    error_code = "database_error"
