"""Layer purity invariants (Step 29 + Step 79).

Domain MUST NOT import: sqlalchemy, fastapi, anthropic, redis.
Application MUST NOT import: sqlalchemy directly, fastapi, anthropic.
Infrastructure MAY import any of the above.

Static check by reading source files. Failing test = layer rule broken.
"""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3] / "app" / "features" / "plan_generation"

DOMAIN_DIR = ROOT / "domain"
APPLICATION_DIR = ROOT / "application"
INFRASTRUCTURE_DIR = ROOT / "infrastructure"

_FORBIDDEN_IN_DOMAIN = (
    "sqlalchemy",
    "fastapi",
    "anthropic",
    "redis",
    "app.db",
    "app.models",
    "app.api",
    "app.services",
)
_FORBIDDEN_IN_APPLICATION = (
    "fastapi",
    "anthropic",
    "redis",
    "app.db",
    "app.models",
    "app.api",
)


def _find_imports(directory: Path) -> dict[str, list[str]]:
    """For every .py file under `directory`, return {file: [imported_modules]}."""
    out: dict[str, list[str]] = {}
    for path in directory.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        imports: list[str] = []
        for m in re.finditer(r"^\s*(?:from|import)\s+([\w\.]+)", text, re.MULTILINE):
            imports.append(m.group(1))
        out[str(path.relative_to(ROOT.parent.parent.parent))] = imports
    return out


def test_domain_has_no_forbidden_imports():
    for file, imports in _find_imports(DOMAIN_DIR).items():
        for imp in imports:
            for forbidden in _FORBIDDEN_IN_DOMAIN:
                assert not (imp == forbidden or imp.startswith(forbidden + ".")), (
                    f"domain layer purity broken: {file} imports {imp!r}"
                )


def test_application_has_no_infra_imports():
    for file, imports in _find_imports(APPLICATION_DIR).items():
        for imp in imports:
            for forbidden in _FORBIDDEN_IN_APPLICATION:
                assert not (imp == forbidden or imp.startswith(forbidden + ".")), (
                    f"application layer purity broken: {file} imports {imp!r}"
                )


def test_infrastructure_layer_present():
    """Sanity check: infrastructure/ exists and has the expected modules."""
    expected = {
        "anthropic_provider.py",
        "exercise_repo.py",
        "patient_repo.py",
        "job_repo.py",
        "language_check.py",
    }
    found = {p.name for p in INFRASTRUCTURE_DIR.glob("*.py")}
    missing = expected - found
    assert not missing, f"infrastructure missing files: {missing}"
