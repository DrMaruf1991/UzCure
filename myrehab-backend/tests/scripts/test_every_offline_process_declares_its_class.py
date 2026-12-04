"""Every host process that sets a non-production ENVIRONMENT label also declares DEPLOYMENT_CLASS.

Engine S1 treats an undeclared DEPLOYMENT_CLASS as a real deployment (fail closed). The staging image
build failed on 2026-10-11 because scripts/verify_clinical_runtime.py declared only ENVIRONMENT=test
(fixed in acca611c). The same omission was measured in three more host entry points:
scripts/generate_bruno_collection.py (ENVIRONMENT=test + SQLite), local.yml (ENVIRONMENT=development,
DB_SSLMODE=disable, DEBUG=true) and .env.example (ENVIRONMENT=development), each of which Settings
refuses without a declared class. This test runs the generator the way a developer does (no class
inherited) and refuses any host script, compose file or env template that sets a test, local or
development label without declaring its class.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_LABEL = re.compile(r"""ENVIRONMENT["']?\s*(?:\]\s*=|=|:|,)\s*["']?(test|development|local)\b""")
_CLASS = re.compile(r"DEPLOYMENT_CLASS")


def _entry_points() -> list[Path]:
    """Host-owned entry points. In the assembled backend the engine's own files
    (ENGINE_FILES.txt) are governed by the engine's guards, not this one."""
    manifest = ROOT / "ENGINE_FILES.txt"
    engine = set(manifest.read_text(encoding="utf-8").splitlines()) if manifest.exists() else set()
    files = [ROOT / ".env.example", *ROOT.glob("*.yml")]
    for folder in ("scripts", "ops", "app/scripts"):
        files.extend((ROOT / folder).rglob("*.py"))
    return [f for f in files if f.is_file() and f.relative_to(ROOT).as_posix() not in engine]


def test_no_entry_point_sets_a_non_production_label_without_its_class():
    missing = []
    for path in _entry_points():
        text = path.read_text(encoding="utf-8", errors="replace")
        if _LABEL.search(text) and not _CLASS.search(text):
            missing.append(path.relative_to(ROOT).as_posix())
    assert missing == [], f"these set ENVIRONMENT=test/development/local but declare no DEPLOYMENT_CLASS: {missing}"


def test_the_detector_sees_the_shapes_it_must():
    for line in ('os.environ["ENVIRONMENT"] = "test"', '"ENVIRONMENT": "test",', "      - ENVIRONMENT=development",
                 "ENVIRONMENT=development"):
        assert _LABEL.search(line), line
    assert not _LABEL.search('os.environ.setdefault("ENVIRONMENT", "production")')


def test_the_bruno_generator_builds_its_spec_without_an_inherited_class():
    env = {k: v for k, v in os.environ.items() if k not in {"DEPLOYMENT_CLASS", "ENVIRONMENT", "DATABASE_URL"}}
    code = (
        "import importlib.util; "
        "spec = importlib.util.spec_from_file_location('bruno_gen', 'scripts/generate_bruno_collection.py'); "
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); m.build_spec(); print('built')"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True,
                            timeout=600)
    assert result.returncode == 0 and "built" in result.stdout, (result.stdout[-1500:], result.stderr[-2500:])
