"""start.sh runs the engine's paid-gate boot check before it migrates or serves.

Staging 2026-10-09: REAL_API_GATE=on with no engineering spend guard would have
refused every plan generation as "budget exhausted" while /health stayed green.
The rule is the engine's (real_api_gate.boot_refusal, tested there); this pins
that the full service runs it under `set -e`, before any migration or worker.
"""
from pathlib import Path

START = (Path(__file__).resolve().parents[2] / "start.sh").read_text(encoding="utf-8")
CHECK = "python -m app.features.plan_generation.infrastructure.real_api_gate"


def test_the_boot_check_runs_before_migrations_and_serving():
    assert START.startswith("#!/bin/bash\nset -e\n")
    assert START.count(CHECK) == 1
    at = START.index(CHECK)
    assert at > START.index('exec bash ./start-mobile.sh'), "the full service runs it, after the role switch"
    for later in ("python scripts/test_migrations.py", "python -m app.scripts.bootstrap", "exec gunicorn"):
        assert at < START.index(later), later
