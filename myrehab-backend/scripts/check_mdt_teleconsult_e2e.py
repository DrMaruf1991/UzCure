#!/usr/bin/env python3
"""CLI wrapper for MDT + Teleconsult E2E flow now hosted under tests/."""

from __future__ import annotations

import os
import sys


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tests.integration.mdt_teleconsult_e2e_flow import cli_main


if __name__ == "__main__":
    try:
        raise SystemExit(cli_main())
    except Exception as exc:  # pragma: no cover - CLI error path
        print(f"E2E RESULT: FAIL -> {exc}", file=sys.stderr)
        raise
