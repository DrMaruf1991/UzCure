"""The committed snapshot of a doctor's job result top-level keys is what the
engine serves (scripts/build_served_result_keys.py). The web guard
(apps/web/scripts/test-served-result-keys.cjs) classifies every key in its copy."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
REGEN = "regenerate: python scripts/build_served_result_keys.py > snapshots/served-result-keys.json (and copy to the web repo)"


def _generated() -> str:
    spec = importlib.util.spec_from_file_location("served_keys", ROOT / "scripts" / "build_served_result_keys.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.render()


def test_the_committed_snapshot_is_what_the_engine_serves():
    assert (ROOT / "snapshots" / "served-result-keys.json").read_text(encoding="utf-8") == _generated(), REGEN


def test_the_snapshot_names_every_generated_plan_field_and_worker_key():
    import json

    snap = json.loads(_generated())
    assert "evidence_gaps" in snap["generated_plan"]
    assert {"__meta", "ai_disclosure", "is_actionable"} <= set(snap["job_result"])


def test_the_web_copy_matches_when_the_web_repo_is_beside():
    web = Path(os.environ.get("MYREHAB_WEB_DIR") or ROOT.parent / "int-web")
    copy = web / "apps" / "web" / "contracts" / "served-result-keys.json"
    if not copy.exists():
        pytest.skip(f"web repo not at {web}")
    assert copy.read_text(encoding="utf-8") == _generated(), REGEN
