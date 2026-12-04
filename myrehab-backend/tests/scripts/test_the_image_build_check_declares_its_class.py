"""The Dockerfile's offline clinical-runtime check runs in a build with no deployment env.

Measured 2026-10-11: the staging release build (engine 8558ed0, host 1a6877d1) failed at
`RUN python scripts/verify_clinical_runtime.py` (exit 1). Engine S1 made an undeclared
DEPLOYMENT_CLASS a real deployment (fail closed), and the script declared only the
retired ENVIRONMENT=test label, so Settings refused its fixture mode, SQLite and sslmode.
The check is an offline fixture process: it declares DEPLOYMENT_CLASS=test itself, and
this test runs it exactly as the image build does, with no DEPLOYMENT_CLASS inherited.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_build_check_passes_without_an_inherited_deployment_class():
    env = {k: v for k, v in os.environ.items() if k not in {"DEPLOYMENT_CLASS", "ENVIRONMENT"}}
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "verify_clinical_runtime.py")],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=600,
    )
    assert result.returncode == 0, (result.stdout[-2000:], result.stderr[-2000:])
