"""PERMANENT guard: no patient AI-consent artefact exists in the running application (app/).

Owner decision 2026-10-09: "remove that, we don't need it, remove it from the system and its tails;
the doctor will confirm after reviewing the plan." The order was given before and still did not ship:
the release head efdab254 kept app/models/ai_consent.py (AIConsent, table ai_consents), the
Patient.ai_consent relationship, the GDPR export's consent block, the plan-generation
ConsentMissingError / AI_CONSENT_MISSING refusal and the has_ai_consent port, and the assembled engine
renamed the same table (same rows, same oid) to retired_consent_records and exported it as
`retired_consent_history` from GET /api/gdpr/consent-history. This guard fails on every one of those.

What it treats as the AI-consent feature (and nothing else):
  * the model / table: AIConsent, ai_consents, and its renamed archive RetiredConsentRecord /
    retired_consent_records (alembic v1213 renamed ai_consents in place; it is the same table);
  * the checks: check_ai_consent, require_ai_consent, has_ai_consent, ConsentMissingError,
    AI_CONSENT_MISSING, and the modules app.core.consent_check, app.api.deps.consent;
  * the endpoints: app.api.endpoints.consent, /api/consent/*, /api/gdpr/consent-history;
  * the about-safety AI section's consent fields (consents, consent_version, is_withdrawn): the AI
    section may state only the structural doctor gate, requires_doctor_approval;
  * the GDPR export field: consent / ai_consent / retired_consent_history in the export or its schema.

Scoped narrowly: the legal and data consents that stay (patient_consent_records /
PatientConsentRecord, data-processing, telemedicine, study, caregiver and notice consent) are never
matched; test_the_matcher_is_narrow proves it. The doctor's gate itself is
tests/api/test_a_generated_plan_reaches_the_patient_only_after_the_doctor_confirms_it.py.

Two independent checks, so neither a renamed string nor a dynamic import slips through:
  1. static: every Python file under app/ is parsed (AST) and every identifier, attribute, import,
     string constant and docstring-free literal is matched;
  2. runtime: the removed modules cannot be imported, no mapped table is the feature's, the mounted
     web and mobile routes contain none of its paths, and the pydantic contracts carry no field of it.
"""
from __future__ import annotations

import ast
import importlib.util
import re
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[2] / "app"

# Names (identifiers, attributes, import targets, table names) of the feature.
FEATURE_NAME = re.compile(
    r"^(?:AIConsent|ai_consents?|RetiredConsentRecord|retired_consent_records?"
    r"|check_ai_consent|require_ai_consent|has_ai_consent|ConsentMissingError|AI_CONSENT_MISSING"
    r"|retired_consent_history|RetiredConsentHistoryDetail|ConsentHistoryResponse"
    r"|retired_choices_audit)$"
)
# Modules of the feature.
FEATURE_MODULES = (
    "app.models.ai_consent",
    "app.models.retired_consent_record",
    "app.core.consent_check",
    "app.api.deps.consent",
    "app.api.endpoints.consent",
)
# String literals of the feature (routes, table names, refusal codes), matched anywhere in a literal.
FEATURE_LITERAL = re.compile(
    r"\bai_consents?\b|\bretired_consent_records?\b|\bAI_CONSENT_MISSING\b|\bretired_consent_history\b"
    r"|/api/consent(?:/|\b)|/consent/(?:grant|status|withdraw)\b|consent-history"
)
FEATURE_TABLES = {"ai_consents", "retired_consent_records"}
FEATURE_ROUTES = ("/api/consent", "/api/gdpr/consent-history")
CONSENT_FIELDS = {"consent", "consents", "ai_consent", "consent_version", "is_withdrawn",
                  "retired_consent_history", "consent_history"}


def _docstring_nodes(tree: ast.AST) -> set[int]:
    """Docstrings may say *that* the feature was removed; code may not use it."""
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                ids.add(id(body[0].value))
    return ids


def _static_hits(source: str) -> list[str]:
    tree = ast.parse(source)
    docstrings = _docstring_nodes(tree)
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and FEATURE_NAME.match(node.id):
            hits.append(f"name {node.id}")
        elif isinstance(node, ast.Attribute) and FEATURE_NAME.match(node.attr):
            hits.append(f"attribute .{node.attr}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                and FEATURE_NAME.match(node.name):
            hits.append(f"definition {node.name}")
        elif isinstance(node, ast.arg) and FEATURE_NAME.match(node.arg):
            hits.append(f"argument {node.arg}")
        elif isinstance(node, ast.keyword) and node.arg and FEATURE_NAME.match(node.arg):
            hits.append(f"keyword {node.arg}=")
        elif isinstance(node, ast.Import):
            hits += [f"import {a.name}" for a in node.names if a.name in FEATURE_MODULES]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module in FEATURE_MODULES:
                hits.append(f"from {module} import")
            for alias in node.names:
                if f"{module}.{alias.name}" in FEATURE_MODULES or FEATURE_NAME.match(alias.name):
                    hits.append(f"from {module} import {alias.name}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            found = FEATURE_LITERAL.search(node.value)
            if found:
                hits.append(f"literal {found.group(0)!r}")
    return hits


def test_the_matcher_sees_every_form_the_feature_took():
    # A guard that cannot see the defect passes while it persists.
    for sample in (
        "from app.models.ai_consent import AIConsent",
        "from app.models.retired_consent_record import RetiredConsentRecord",
        "import app.core.consent_check",
        "from app.api.deps import consent as d\nfrom app.api.deps.consent import require_ai_consent",
        "from app.api.endpoints.consent import router",
        "x = check_ai_consent(db, 1)",
        "async def has_ai_consent(self, patient_id): ...",
        "raise ConsentMissingError()",
        "code = 'AI_CONSENT_MISSING'",
        "ai_consent = relationship('AIConsent')",
        "__tablename__ = 'retired_consent_records'",
        "db.execute(text('DELETE FROM ai_consents WHERE patient_id = :pid'))",
        "export = {'retired_consent_history': rows}",
        "@router.get('/consent-history')\ndef h(): ...",
        "app.include_router(r, prefix='/api/consent')",
        "class ConsentHistoryResponse: ...",
    ):
        assert _static_hits(sample), sample


def test_the_matcher_is_narrow():
    # The consents that stay are never matched, and a docstring may record the removal.
    for sample in (
        "from app.models.patient_consent_record import PatientConsentRecord",
        "db.execute(text('DELETE FROM patient_consent_records WHERE patient_id = :pid'))",
        "study_consent_at = None\nconsent_text_shown = 'Data processing consent'",
        "teleconsult_consent = True\ncaregiver_consent = True",
        '"""There is no ai_consents table any more (owner decision 2026-10-09)."""',
        "def f():\n    'No /api/consent route and no AIConsent model remain.'\n    return 1",
    ):
        assert not _static_hits(sample), (sample, _static_hits(sample))


def test_no_python_file_under_app_uses_the_ai_consent_feature():
    offenders = []
    for path in sorted(APP.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        for hit in _static_hits(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.relative_to(APP.parent).as_posix()}: {hit}")
    assert offenders == [], "patient AI-consent artefacts in app/:\n" + "\n".join(offenders)


@pytest.mark.parametrize("module", FEATURE_MODULES)
def test_no_module_of_the_feature_can_be_imported(module):
    assert importlib.util.find_spec(module) is None, f"{module} exists"


def test_no_mapped_model_holds_the_feature_and_a_patient_has_no_consent_relationship():
    import app.models  # noqa: F401  (registers every model)
    from app.db.database import Base
    from app.models.patient import Patient

    assert not FEATURE_TABLES & set(Base.metadata.tables), FEATURE_TABLES & set(Base.metadata.tables)
    mapped = {m.class_.__name__ for m in Base.registry.mappers}
    assert not {"AIConsent", "RetiredConsentRecord"} & mapped
    for name in ("ai_consent", "ai_consents", "retired_consent_records"):
        assert not hasattr(Patient, name), name


def test_no_mounted_web_or_mobile_route_serves_the_feature():
    from fastapi import FastAPI

    from app.bootstrap.mobile_routes import register_mobile_routes
    from app.main import app

    mobile = FastAPI()
    register_mobile_routes(mobile)
    for name, served in (("web", app), ("mobile", mobile)):
        paths = set(served.openapi()["paths"])
        leaked = sorted(p for p in paths if p.startswith(FEATURE_ROUTES))
        assert leaked == [], f"{name} serves {leaked}"


def test_the_about_safety_ai_section_states_only_the_doctor_gate():
    from app.api.endpoints.about_safety import AboutSafetyResponse, AiAssistance

    assert set(AiAssistance.model_fields) == {"requires_doctor_approval"}
    assert AiAssistance().requires_doctor_approval is True
    assert not CONSENT_FIELDS & set(AboutSafetyResponse.model_fields)


def test_the_gdpr_export_contract_carries_no_ai_consent_field():
    from app.schemas import responses

    export = responses.GdprExportResponse
    assert not CONSENT_FIELDS & set(export.model_fields), set(export.model_fields)
    for name in ("RetiredConsentHistoryDetail", "ConsentHistoryResponse"):
        assert not hasattr(responses, name), name
