#!/usr/bin/env python3
"""Entry point for the Webhook Delivery Engine CLI and API server."""

from __future__ import annotations

import sys

from webhook_engine.cli import main


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
