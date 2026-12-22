"""Tests for environment configuration validation and structured JSON logging."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from webhook_engine.config import Settings, load_dotenv
from webhook_engine.exceptions import ConfigurationError
from webhook_engine.logging_config import JsonFormatter, correlation_id_var, redact_value


def test_settings_from_env_parses_values() -> None:
    s = Settings.from_env(
        {
            "WEBHOOK_PORT": "9090",
            "WEBHOOK_ENV": "staging",
            "WEBHOOK_API_KEY": "secret-key-value-1234",
            "WEBHOOK_ALLOW_HTTP": "true",
            "WEBHOOK_WORKER_CONCURRENCY": "8",
            "WEBHOOK_JITTER_RATIO": "0.5",
            "WEBHOOK_LOG_LEVEL": "debug",
            "WEBHOOK_LOG_FORMAT": "text",
        }
    )
    assert s.port == 9090
    assert s.env == "staging"
    assert s.allow_http is True
    assert s.worker_concurrency == 8
    assert s.jitter_ratio == 0.5
    assert s.log_level == "DEBUG"
    assert s.log_format == "text"


@pytest.mark.parametrize(
    "overrides",
    [
        {"WEBHOOK_PORT": "99999"},
        {"WEBHOOK_PORT": "abc"},
        {"WEBHOOK_ENV": "unknown"},
        {"WEBHOOK_ALLOW_HTTP": "maybe"},
        {"WEBHOOK_JITTER_RATIO": "1.5"},
        {"WEBHOOK_BACKOFF_BASE_SECONDS": "100", "WEBHOOK_BACKOFF_MAX_SECONDS": "10"},
        {"WEBHOOK_LOG_LEVEL": "VERBOSE"},
        {"WEBHOOK_LOG_FORMAT": "xml"},
    ],
)
def test_settings_rejects_invalid_values(overrides: dict[str, str]) -> None:
    with pytest.raises(ConfigurationError):
        Settings.from_env(overrides)


def test_production_mode_enforces_security_guards() -> None:
    with pytest.raises(ConfigurationError, match="WEBHOOK_API_KEY"):
        Settings.from_env({"WEBHOOK_ENV": "production", "WEBHOOK_API_KEY": "short"})

    with pytest.raises(ConfigurationError, match="WEBHOOK_ALLOW_PRIVATE_URLS"):
        Settings.from_env(
            {
                "WEBHOOK_ENV": "production",
                "WEBHOOK_API_KEY": "a" * 24,
                "WEBHOOK_ALLOW_PRIVATE_URLS": "true",
            }
        )

    with pytest.raises(ConfigurationError, match="WEBHOOK_ALLOW_HTTP"):
        Settings.from_env(
            {
                "WEBHOOK_ENV": "production",
                "WEBHOOK_API_KEY": "a" * 24,
                "WEBHOOK_ALLOW_HTTP": "true",
            }
        )

    valid = Settings.from_env(
        {
            "WEBHOOK_ENV": "production",
            "WEBHOOK_API_KEY": "a" * 24,
        }
    )
    assert valid.env == "production"


def test_load_dotenv_does_not_override_existing_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        '# Comment\nTEST_DOTENV_A="hello"\nTEST_DOTENV_B=from_file\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("TEST_DOTENV_B", "from_os")
    monkeypatch.delenv("TEST_DOTENV_A", raising=False)

    loaded = load_dotenv(env_file)
    assert loaded == {"TEST_DOTENV_A": "hello"}
    assert "TEST_DOTENV_B" not in loaded


def test_json_formatter_redacts_secrets_and_includes_correlation_id() -> None:
    formatter = JsonFormatter()
    token = correlation_id_var.set("cid_test_123")
    try:
        record = logging.LogRecord(
            name="webhook_engine.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Dispatching webhook",
            args=(),
            exc_info=None,
        )
        record.signing_secret = "whsec_top_secret"
        record.api_key = "super_secret_api_key"
        record.endpoint_id = "ep_1"
        parsed = json.loads(formatter.format(record))
    finally:
        correlation_id_var.reset(token)

    assert parsed["correlation_id"] == "cid_test_123"
    assert parsed["endpoint_id"] == "ep_1"
    assert parsed["signing_secret"] == "[REDACTED]"
    assert parsed["api_key"] == "[REDACTED]"


def test_redact_value_nested_dict() -> None:
    assert redact_value("meta", {"token": "abc", "ok": 1}) == {
        "token": "[REDACTED]",
        "ok": 1,
    }
