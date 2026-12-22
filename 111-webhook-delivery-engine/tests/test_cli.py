"""Tests for CLI subcommands."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from webhook_engine.cli import main
from webhook_engine.security import build_signature_header


def test_cli_generate_key_and_verify(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["generate-key"]) == 0
    key = capsys.readouterr().out.strip()
    assert len(key) >= 32

    secret = "whsec_cli_secret"
    payload = '{"hello":"world"}'
    sig, _ts = build_signature_header([secret], payload)

    assert main(["verify", "--signature", sig, "--secret", secret, "--payload", payload]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True

    assert main(["verify", "--signature", sig, "--secret", "wrong", "--payload", payload]) == 1
    assert json.loads(capsys.readouterr().out)["valid"] is False


def test_cli_end_to_end_local_workflow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    webhook_receiver,
) -> None:
    recv_url, state = webhook_receiver
    db_file = tmp_path / "cli.db"
    monkeypatch.setenv("WEBHOOK_DB_PATH", str(db_file))
    monkeypatch.setenv("WEBHOOK_ALLOW_HTTP", "true")
    monkeypatch.setenv("WEBHOOK_ALLOW_PRIVATE_URLS", "true")
    monkeypatch.setenv("WEBHOOK_LOG_LEVEL", "ERROR")

    assert main(["init-db"]) == 0
    init_out = json.loads(capsys.readouterr().out)
    assert init_out["schema_version"] == 1

    assert (
        main(["endpoints", "add", "--url", f"{recv_url}/cli", "--event", "order.*"]) == 0
    )
    ep = json.loads(capsys.readouterr().out)
    assert ep["id"].startswith("ep_")

    assert (
        main(
            [
                "events",
                "publish",
                "--type",
                "order.shipped",
                "--payload",
                '{"tracking":"TRK123"}',
            ]
        )
        == 0
    )
    pub = json.loads(capsys.readouterr().out)
    assert len(pub["deliveries"]) == 1

    assert main(["run-once"]) == 0
    run_out = json.loads(capsys.readouterr().out)
    assert run_out["processed_deliveries"] == 1
    assert len(state.requests) == 1

    assert main(["metrics"]) == 0
    metrics = json.loads(capsys.readouterr().out)
    assert metrics["deliveries"]["succeeded"] == 1
