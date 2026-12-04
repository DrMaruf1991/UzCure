"""A-CALL-3 / RC-01: the three-call pipeline is the only one. The incumbent's
modules, flags, settings, wiring and stale documents are gone."""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PG = "app.features.plan_generation"
DELETED_MODULES = tuple(
    f"{PG}.{name}"
    for name in (
        "application.clinical_safety_interpreter", "application.use_case",
        "application.claim_provenance", "application.safety_check",
        "infrastructure.prompt_builder", "application.patient_fidelity",
        "application.complexity_router", "infrastructure.segmented_generator",
        "infrastructure.case_interpretation", "application.language_repair",
        "application.grounded_claims", "infrastructure.segments",
        "application.claim_transaction", "application.evidence_search_condition",
        "application.structured_case", "application.verdict_reconciler",
        "domain.evidence_currency", "application.exercise_suitability",
        "infrastructure.cooldown_guard", "api.deps", "_logging",
    )
)
DELETED_SETTINGS = (
    "PLAN_V3_CANDIDATE_ENABLED", "PLAN_V3_CANDIDATE_SHADOW_ONLY",
    "PLAN_V2_SEGMENTED_ENABLED", "PLAN_V2_MAX_RETRIES", "PLAN_V2_EXERCISE_POOL_LIMIT",
    "PLAN_V2_INVENTED_MAX_FRACTION", "PLAN_V2_SUPPLEMENTARY_EVIDENCE_TIMEOUT_SECONDS",
    "PLAN_V2_FAILURE_COOLDOWN_SECONDS", "PLAN_V2_LANGUAGE_CHECK_ENABLED",
    "PLAN_V2_OPENAI_FALLBACK_ENABLED", "PLAN_V2_AUTO_TOOL_GRACE_SECONDS",
    "PLAN_V2_MAX_OUTPUT_TOKENS",
)


@pytest.mark.parametrize("module", DELETED_MODULES)
def test_the_incumbent_module_is_deleted(module):
    assert importlib.util.find_spec(module) is None


def test_nothing_under_app_imports_an_incumbent_module():
    offenders = []
    for path in sorted((REPO / "app").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module:
                targets = {node.module} | {f"{node.module}.{alias.name}" for alias in node.names}
                if targets & set(DELETED_MODULES):
                    offenders.append(f"{path.relative_to(REPO)}: {node.module}")
            elif isinstance(node, ast.Import):
                offenders.extend(
                    f"{path.relative_to(REPO)}: {alias.name}"
                    for alias in node.names
                    if alias.name in DELETED_MODULES
                )
    assert offenders == []


@pytest.mark.parametrize("name", DELETED_SETTINGS)
def test_the_incumbent_setting_is_gone(name):
    from app.features.plan_generation.settings import PlanV2Settings

    assert name not in PlanV2Settings.model_fields


def test_the_worker_has_one_generation_path():
    source = (REPO / "app/features/plan_generation/jobs/worker.py").read_text(encoding="utf-8")
    assert "_candidate_enabled" not in source
    assert "GeneratePlanUseCase" not in source


def test_the_policy_is_always_required():
    source = (REPO / "app/features/plan_generation/infrastructure/configured_policy.py").read_text(encoding="utf-8")
    assert "PLAN_V3_CANDIDATE_ENABLED" not in source


def test_an_enqueue_without_a_policy_bundle_is_refused_503(monkeypatch):
    """The real `require_generation_policy()`, no bundle: the route answers 503
    before any chart is captured or job scheduled (D1)."""
    import asyncio
    from types import SimpleNamespace

    from fastapi import Response

    from app.core.exception_handler import AppException
    from app.features.plan_generation.api import routes
    from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
    from app.features.plan_generation.settings import get_plan_v2_settings

    async def receipt(db, **values):
        await values["prepare_payload"]()
        raise AssertionError("a refused intent reached its receipt")

    async def must_not_capture(*args, **kwargs):
        raise AssertionError("a refused intent captured a chart")

    monkeypatch.setattr(routes, "assert_patient_access", lambda *args: None)
    monkeypatch.setattr(routes, "assemble_patient360_snapshot", must_not_capture)
    monkeypatch.setattr(routes, "enqueue_submission", receipt)
    monkeypatch.setattr(routes, "schedule_job", lambda *args: pytest.fail("a refused intent was scheduled"))
    monkeypatch.setenv("PLAN_V3_POLICY_BUNDLE", "")  # tests/conftest.py sets a test bundle
    get_plan_v2_settings.cache_clear()
    body = GeneratePlanRequestDTO(
        patient_id=42, case_history_text="Complete unchanged chronic stroke case: sixty-four year old woman, twelve weeks after left ischaemic stroke, walking with a stick, cleared for outpatient strengthening and balance training.", output_language="en"
    )
    try:
        with pytest.raises(AppException) as exc:
            asyncio.run(
                routes.enqueue_plan_job(
                    request=None, body=body, response=Response(), idempotency_key="no-bundle",
                    db=object(), current_user=SimpleNamespace(id=1, role="doctor"), clinic_id=1,
                )
            )
    finally:
        get_plan_v2_settings.cache_clear()
    assert exc.value.status_code == 503
    assert exc.value.message_key.name == "CLINICAL_POLICY_NOT_APPROVED"


def test_only_c1_stage_literals_remain_with_no_allowlist():
    from tests.unit.test_only_c1_stage_labels_reach_a_provider import stage_literals_outside_c1

    assert stage_literals_outside_c1(REPO, set()) == []


def test_the_progress_vocabulary_is_exactly_c3():
    from app.features.plan_generation.domain import progress_steps

    assert progress_steps.ALL_STEPS == progress_steps.PROGRESS_STEPS
    assert not hasattr(progress_steps, "GENERATION_STEPS")


def test_the_stale_v2_documents_are_deleted():
    assert not (REPO / "docs/plan_v2_runbook.md").exists()
    assert not (REPO / "docs/plan_v2_architecture.md").exists()
