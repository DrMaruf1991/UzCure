"""The host serves no patient AI-consent surface, and no file of the host names the removed feature.

Owner decision 2026-10-09: "remove that, we don't need it, remove it from the system and its tails; the
doctor will confirm after reviewing the plan." The host's half of the removal: the /api/consent routes
(grant, status, withdraw), the consent check and its FastAPI dependency, the GDPR consent-history route,
the export/erasure reads, the about-safety consent block and the generation refusal for a missing
consent. The engine's tests/unit/test_no_patient_consent_gate_remains.py is the same text guard over
the engine checkout; in the assembled backend both walk the whole tree. The doctor's gate is
tests/api/test_a_generated_plan_reaches_the_patient_only_after_the_doctor_confirms_it.py.

Exempt, each because it is a record of the past rather than the running system: alembic/versions/ and
alembic/frozen/ (the historical chain; v1214 drops the table after it), the historical revision id
v083_*, the engine's defect-inheritance ledger and its resolution evidence, its pre-v2 byte manifest,
docs/superpowers/ (dated host plans), host-integration/engine-removed-files.txt `remove` rows, this
file, the engine's counterpart, the migration's own test and the other removal guards (which name what
they forbid).
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SELF = Path(__file__).resolve().relative_to(ROOT).as_posix()

FORBIDDEN = re.compile(
    r"ai[_-]?consent"  # ai_consents, has_/check_/require_ai_consent, AI_CONSENT_MISSING, AIConsent, ai-consent
    r"|ConsentMissingError"
    r"|consent_check"  # app/core/consent_check.py
    r"|deps[./]consent\b"  # app/api/deps/consent.py
    r"|endpoints[./]consent\b"  # app/api/endpoints/consent.py and its router import
    r"|/api/consent\b"
    r"|/consent/(?:grant|status|withdraw)\b"
    r"|consent-history"
    r"|composerRefusedConsent",
    re.IGNORECASE,
)
HISTORICAL_REVISION = re.compile(r"v083_ai_consent|v1214_drop_ai_consent_table")

EXEMPT_PREFIXES = (
    "alembic/versions/",
    "alembic/frozen/",
    "ledger/resolutions/",
    "docs/superpowers/",
)
EXEMPT_FILES = {
    SELF,
    "tests/migrations/test_v1214_drop_ai_consent_table.py",
    # The historical migration tests: v1213 renamed ai_consents and the linear-tail round trip probes
    # the table under that name below v1213. They test the chain's past, not the running system.
    "tests/migrations/test_v1213_research_consent_retirement.py",
    "tests/migrations/test_the_linear_tail_round_trips_to_v1204.py",
    # The assembly's file-identity manifest lists file names (including the removal guards').
    "ASSEMBLED_FILES.json",
    "tests/unit/test_no_patient_consent_gate_remains.py",
    # The other removal guards name what they forbid.
    "tests/api/test_the_patient_ai_consent_feature_stays_removed.py",
    "tests/api/test_research_feature_removed.py",
    "tests/migrations/test_the_head_holds_no_ai_consent_table.py",
    "OLD_ENGINE_FILE_MANIFEST.json",
    "V2-DEFECT-INHERITANCE-LEDGER.json",
    "V2-DEFECT-INHERITANCE-LEDGER.md",
    "scripts/build_defect_inheritance_ledger.py",
    "scripts/defect_ledger_testruns.json",
}
REMOVAL_LIST = "host-integration/engine-removed-files.txt"
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv",
             "venv", "htmlcov"}


def _files() -> list[str]:
    if (ROOT / ".git").exists():
        out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True).stdout
        return sorted(p for p in out.decode("utf-8").split("\0") if p)
    found = []
    for directory, dirs, names in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            found.append((Path(directory) / name).relative_to(ROOT).as_posix())
    return sorted(found)


def _exempt(rel: str) -> bool:
    return rel in EXEMPT_FILES or rel.startswith(EXEMPT_PREFIXES)


def _hits(text: str) -> list[str]:
    return [m.group(0) for m in FORBIDDEN.finditer(HISTORICAL_REVISION.sub("", text))]


def test_the_matcher_sees_every_form_the_feature_took():
    # A guard that cannot see the defect passes while it persists: each historical spelling is caught.
    for sample in (
        "from app.models.ai_consent import AIConsent", "ai_consents", "has_ai_consent", "check_ai_consent",
        "require_ai_consent", "AI_CONSENT_MISSING", "refusal.AI_CONSENT_MISSING", "ConsentMissingError",
        "from app.core.consent_check import x", "app/api/deps/consent.py", "app.api.endpoints.consent",
        '"/api/consent/grant"', "client.get('/api/consent/status')", "/api/gdpr/consent-history",
        "composerRefusedConsent", "ai-consent",
    ):
        assert _hits(sample), sample
    # Other consents stay: data processing, telemedicine, study, caregiver and notice consent are not this.
    for sample in ("patient_consent_records", "study_consent_at", "consent_text_shown", "teleconsult",
                   "alembic/versions/v083_ai_consent.py", "Data processing consent"):
        assert not _hits(sample), sample


def test_no_file_names_the_removed_patient_ai_consent_feature():
    offenders = []
    for rel in _files():
        if _exempt(rel):
            continue
        path = ROOT / rel
        if not path.is_file():
            continue
        try:
            text = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if rel == REMOVAL_LIST and line.startswith("remove\t"):
                continue
            found = _hits(line)
            if found:
                offenders.append(f"{rel}:{number}: {sorted(set(found))}")
    assert offenders == [], "the removed patient AI-consent feature reappeared:\n" + "\n".join(offenders)


def test_no_model_maps_the_dropped_table_and_a_patient_has_no_consent_relationship():
    import app.models  # noqa: F401  (registers every model)
    from app.db.database import Base
    from app.models.patient import Patient

    assert "ai_consents" not in Base.metadata.tables
    assert not hasattr(Patient, "ai_consent")
    with pytest.raises(ImportError):
        __import__("app.models.ai_consent")


_REMOVED = ("/api/consent", "/api/gdpr/consent-history")


def _schema_paths(app) -> set[str]:
    return set(app.openapi()["paths"])


def test_neither_the_web_nor_the_mobile_api_serves_a_patient_consent_route():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.bootstrap.mobile_routes import register_mobile_routes
    from app.main import app

    mobile = FastAPI()
    register_mobile_routes(mobile)
    for name, served in (("web", _schema_paths(app)), ("mobile", _schema_paths(mobile))):
        leaked = sorted(p for p in served if p.startswith(_REMOVED))
        assert leaked == [], f"{name} API still documents {leaked}"
    # The schema can omit a route (include_in_schema=False); the router cannot: an unrouted path
    # answers the framework's bare 404 before any authentication runs.
    client = TestClient(app)
    for method, path in (("GET", "/api/consent/status"), ("POST", "/api/consent/grant"),
                         ("POST", "/api/consent/withdraw"), ("GET", "/api/gdpr/consent-history")):
        reply = client.request(method, path)
        assert (reply.status_code, reply.json()) == (404, {"detail": "Not Found"}), (path, reply.text)
    # The GDPR rights themselves stay.
    assert {"/api/gdpr/export", "/api/gdpr/delete"} <= _schema_paths(app)
