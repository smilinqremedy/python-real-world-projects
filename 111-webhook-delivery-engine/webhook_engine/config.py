"""Environment-driven application configuration with strict validation."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .exceptions import ConfigurationError

_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off", ""}
_VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
_VALID_LOG_FORMATS = {"json", "text"}
_VALID_ENVS = {"development", "staging", "production", "test"}


def _parse_bool(name: str, raw: str | None, default: bool) -> bool:
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    raise ConfigurationError(f"Invalid boolean value for {name}: {raw!r}")


def _parse_int(name: str, raw: str | None, default: int, *, minimum: int = 0) -> int:
    if raw is None or raw.strip() == "":
        value = default
    else:
        try:
            value = int(raw.strip())
        except ValueError as exc:
            raise ConfigurationError(f"Invalid integer value for {name}: {raw!r}") from exc
    if value < minimum:
        raise ConfigurationError(f"{name} must be >= {minimum}, got {value}")
    return value


def _parse_float(
    name: str,
    raw: str | None,
    default: float,
    *,
    minimum: float = 0.0,
    maximum: float | None = None,
) -> float:
    if raw is None or raw.strip() == "":
        value = default
    else:
        try:
            value = float(raw.strip())
        except ValueError as exc:
            raise ConfigurationError(f"Invalid float value for {name}: {raw!r}") from exc
    if value < minimum:
        raise ConfigurationError(f"{name} must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise ConfigurationError(f"{name} must be <= {maximum}, got {value}")
    return value


def load_dotenv(path: str | Path = ".env") -> dict[str, str]:
    """Load simple KEY=VALUE pairs from a .env file without overriding existing env vars."""
    env_path = Path(path)
    loaded: dict[str, str] = {}
    if not env_path.is_file():
        return loaded
    for line_no, raw_line in enumerate(env_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ConfigurationError(f"Malformed line {line_no} in {env_path}: expected KEY=VALUE")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if not key:
            raise ConfigurationError(f"Empty key on line {line_no} in {env_path}")
        if key not in os.environ:
            os.environ[key] = value
            loaded[key] = value
    return loaded


@dataclass(frozen=True)
class Settings:
    """Immutable validated runtime configuration."""

    db_path: str = "data/webhook_engine.db"
    host: str = "127.0.0.1"
    port: int = 8080
    env: str = "development"
    api_key: str = ""
    allow_unauthenticated: bool = False
    allow_http: bool = False
    allow_private_urls: bool = False
    signature_tolerance_seconds: int = 300
    secret_rotation_grace_seconds: int = 86400
    max_payload_bytes: int = 262_144
    max_response_bytes: int = 4_096
    worker_concurrency: int = 4
    worker_poll_interval_seconds: float = 1.0
    lease_seconds: int = 30
    request_timeout_seconds: float = 10.0
    max_attempts: int = 5
    backoff_base_seconds: float = 5.0
    backoff_max_seconds: float = 3600.0
    jitter_ratio: float = 0.25
    cb_failure_threshold: int = 5
    cb_cooldown_seconds: float = 60.0
    log_level: str = "INFO"
    log_format: str = "json"
    user_agent: str = "WebhookDeliveryEngine/1.0"

    def validate(self) -> None:
        """Enforce cross-field and environment-specific safety invariants."""
        if self.env not in _VALID_ENVS:
            raise ConfigurationError(
                f"WEBHOOK_ENV must be one of {sorted(_VALID_ENVS)}, got {self.env!r}"
            )
        if not (1 <= self.port <= 65535):
            raise ConfigurationError(f"WEBHOOK_PORT must be between 1 and 65535, got {self.port}")
        if self.log_level.upper() not in _VALID_LOG_LEVELS:
            raise ConfigurationError(
                f"WEBHOOK_LOG_LEVEL must be one of {sorted(_VALID_LOG_LEVELS)}, got {self.log_level!r}"
            )
        if self.log_format.lower() not in _VALID_LOG_FORMATS:
            raise ConfigurationError(
                f"WEBHOOK_LOG_FORMAT must be one of {sorted(_VALID_LOG_FORMATS)}, got {self.log_format!r}"
            )
        if self.backoff_base_seconds > self.backoff_max_seconds:
            raise ConfigurationError(
                "WEBHOOK_BACKOFF_BASE_SECONDS cannot exceed WEBHOOK_BACKOFF_MAX_SECONDS"
            )
        if self.worker_concurrency < 1:
            raise ConfigurationError("WEBHOOK_WORKER_CONCURRENCY must be >= 1")
        if self.max_attempts < 1:
            raise ConfigurationError("WEBHOOK_MAX_ATTEMPTS must be >= 1")
        if self.lease_seconds < 1:
            raise ConfigurationError("WEBHOOK_LEASE_SECONDS must be >= 1")
        if self.max_payload_bytes < 1:
            raise ConfigurationError("WEBHOOK_MAX_PAYLOAD_BYTES must be >= 1")
        if self.max_response_bytes < 1:
            raise ConfigurationError("WEBHOOK_MAX_RESPONSE_BYTES must be >= 1")
        if self.env == "production":
            if not self.api_key or len(self.api_key) < 16:
                raise ConfigurationError(
                    "Production mode requires WEBHOOK_API_KEY of at least 16 characters"
                )
            if self.allow_unauthenticated:
                raise ConfigurationError(
                    "WEBHOOK_ALLOW_UNAUTHENTICATED cannot be true in production mode"
                )
            if self.allow_private_urls:
                raise ConfigurationError(
                    "WEBHOOK_ALLOW_PRIVATE_URLS cannot be true in production mode"
                )
            if self.allow_http:
                raise ConfigurationError(
                    "WEBHOOK_ALLOW_HTTP cannot be true in production mode"
                )
        if self.api_key == "" and not self.allow_unauthenticated and self.env != "test":
            # Allowed when constructing Settings for offline CLI/library use;
            # API server enforces authentication startup guard explicitly.
            pass

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "Settings":
        """Build and validate Settings from environment variables."""
        env = environ if environ is not None else os.environ
        settings = cls(
            db_path=env.get("WEBHOOK_DB_PATH", "data/webhook_engine.db").strip()
            or "data/webhook_engine.db",
            host=env.get("WEBHOOK_HOST", "127.0.0.1").strip() or "127.0.0.1",
            port=_parse_int("WEBHOOK_PORT", env.get("WEBHOOK_PORT"), 8080, minimum=1),
            env=(env.get("WEBHOOK_ENV", "development").strip().lower() or "development"),
            api_key=env.get("WEBHOOK_API_KEY", "").strip(),
            allow_unauthenticated=_parse_bool(
                "WEBHOOK_ALLOW_UNAUTHENTICATED",
                env.get("WEBHOOK_ALLOW_UNAUTHENTICATED"),
                False,
            ),
            allow_http=_parse_bool("WEBHOOK_ALLOW_HTTP", env.get("WEBHOOK_ALLOW_HTTP"), False),
            allow_private_urls=_parse_bool(
                "WEBHOOK_ALLOW_PRIVATE_URLS", env.get("WEBHOOK_ALLOW_PRIVATE_URLS"), False
            ),
            signature_tolerance_seconds=_parse_int(
                "WEBHOOK_SIGNATURE_TOLERANCE_SECONDS",
                env.get("WEBHOOK_SIGNATURE_TOLERANCE_SECONDS"),
                300,
                minimum=1,
            ),
            secret_rotation_grace_seconds=_parse_int(
                "WEBHOOK_SECRET_ROTATION_GRACE_SECONDS",
                env.get("WEBHOOK_SECRET_ROTATION_GRACE_SECONDS"),
                86400,
                minimum=0,
            ),
            max_payload_bytes=_parse_int(
                "WEBHOOK_MAX_PAYLOAD_BYTES",
                env.get("WEBHOOK_MAX_PAYLOAD_BYTES"),
                262_144,
                minimum=1,
            ),
            max_response_bytes=_parse_int(
                "WEBHOOK_MAX_RESPONSE_BYTES",
                env.get("WEBHOOK_MAX_RESPONSE_BYTES"),
                4_096,
                minimum=1,
            ),
            worker_concurrency=_parse_int(
                "WEBHOOK_WORKER_CONCURRENCY",
                env.get("WEBHOOK_WORKER_CONCURRENCY"),
                4,
                minimum=1,
            ),
            worker_poll_interval_seconds=_parse_float(
                "WEBHOOK_WORKER_POLL_INTERVAL_SECONDS",
                env.get("WEBHOOK_WORKER_POLL_INTERVAL_SECONDS"),
                1.0,
                minimum=0.05,
            ),
            lease_seconds=_parse_int(
                "WEBHOOK_LEASE_SECONDS", env.get("WEBHOOK_LEASE_SECONDS"), 30, minimum=1
            ),
            request_timeout_seconds=_parse_float(
                "WEBHOOK_REQUEST_TIMEOUT_SECONDS",
                env.get("WEBHOOK_REQUEST_TIMEOUT_SECONDS"),
                10.0,
                minimum=0.1,
            ),
            max_attempts=_parse_int(
                "WEBHOOK_MAX_ATTEMPTS", env.get("WEBHOOK_MAX_ATTEMPTS"), 5, minimum=1
            ),
            backoff_base_seconds=_parse_float(
                "WEBHOOK_BACKOFF_BASE_SECONDS",
                env.get("WEBHOOK_BACKOFF_BASE_SECONDS"),
                5.0,
                minimum=0.0,
            ),
            backoff_max_seconds=_parse_float(
                "WEBHOOK_BACKOFF_MAX_SECONDS",
                env.get("WEBHOOK_BACKOFF_MAX_SECONDS"),
                3600.0,
                minimum=0.0,
            ),
            jitter_ratio=_parse_float(
                "WEBHOOK_JITTER_RATIO",
                env.get("WEBHOOK_JITTER_RATIO"),
                0.25,
                minimum=0.0,
                maximum=1.0,
            ),
            cb_failure_threshold=_parse_int(
                "WEBHOOK_CB_FAILURE_THRESHOLD",
                env.get("WEBHOOK_CB_FAILURE_THRESHOLD"),
                5,
                minimum=1,
            ),
            cb_cooldown_seconds=_parse_float(
                "WEBHOOK_CB_COOLDOWN_SECONDS",
                env.get("WEBHOOK_CB_COOLDOWN_SECONDS"),
                60.0,
                minimum=0.0,
            ),
            log_level=(env.get("WEBHOOK_LOG_LEVEL", "INFO").strip().upper() or "INFO"),
            log_format=(env.get("WEBHOOK_LOG_FORMAT", "json").strip().lower() or "json"),
        )
        settings.validate()
        return settings
