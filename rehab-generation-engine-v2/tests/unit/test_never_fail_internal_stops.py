"""NEVER-FAIL (owner 2026-10-04): an internal stop is a doctor draft, never a failed job.

One funnel (application/doctor_draft.deliver_stop_as_draft, called once from
CandidatePipeline.run) turns every stop that is not a wait for the AI service
into a signed draft: the plan contract's fail-closed body (abstaining verdict,
no phases, the typed reason in the plan's language), a Doctor Attention finding
that names the cause, and nothing unverified. The runner returns it as a plan;
the worker persists it as `succeeded`; approval refuses it until the doctor
writes the plan. A stop that waits for the service is untouched (transient
class). No test makes a provider call.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application import doctor_draft
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_runner import (
    CandidateTechnicalFailure,
    to_generation_outcome,
)
from app.features.plan_generation.application.review_localization import review_detail
from app.features.plan_generation.policy import failure_policy as fp
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests.never_fail_support import assert_delivered_as_draft

CASE = (
    "68-year-old woman, five days after RIGHT total knee arthroplasty. "
    "Range of motion 0-70 degrees, pain 4/10, walking with a frame. "
    "Paracetamol and enoxaparin. Allergy: penicillin, documented rash."
)
LANGUAGES = ("en", "ru", "uz", "uz-cyrl")
LAYERS = ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 20)
    return dict(candidate_hooks.HOOKS)


def _run(provider, *, case=CASE, language="en", subject=None):
    return asyncio.run(
        CandidatePipeline(
            llm=provider,
            evidence_retriever=BenchEvidence(),
            exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
            policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
            provider_name="bench",
        ).run(
            case_text=case,
            target_language=language,
            source_ids=["src-1", "src-2"],
            subject=subject or {"patient_id": 7, "clinic_id": 3, "job_id": "j-1", "doctor_id": 11},
        )
    )


# ── d1: no structured output after its one retry, at every layer ─────────────


@pytest.mark.parametrize("stage", LAYERS)
def test_no_structured_output_at_any_layer_is_a_doctor_draft(hooks, stage):
    class Malformed(SchemaDrivenProvider):
        async def call_with_tool(self, req):
            response = await super().call_with_tool(req)
            if req.generation_stage == stage:
                object.__setattr__(response, "tool_input", None)
            return response

    outcome = _run(Malformed(hooks=hooks))
    assert outcome.disposition == "TECHNICAL_FAILURE" and outcome.failure == "invalid_json"
    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.MODEL_OUTPUT_UNUSABLE)
    assert outcome.artifact["draft"]["stage"] == stage.split("_")[0]
    if stage != "assess_patient_context":
        # Layer 1 succeeded: its membership-checked facts reach the doctor, labelled unverified.
        assert generated.plan.case_facts
        assert all(f.annotation_authority in {"unverified", "accepted_record"} for f in generated.plan.case_facts)


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_draft_reason_is_in_the_plans_language(hooks, language):
    class Malformed(SchemaDrivenProvider):
        async def call_with_tool(self, req):
            response = await super().call_with_tool(req)
            if req.generation_stage == "author_grounded_rehabilitation_plan":
                object.__setattr__(response, "tool_input", None)
            return response

    outcome = _run(Malformed(hooks=hooks), language=language)
    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.MODEL_OUTPUT_UNUSABLE, language=language)
    assert generated.plan.findings[0].detail == review_detail(doctor_draft.MODEL_OUTPUT_UNUSABLE, language)


# ── a paid call that failed is the stage's one call (three-call contract) ───
#
# Owner, 2026-10-09: exactly three paid calls and no retry of any kind. A
# timed-out request reached the AI service; waiting could only end in buying it
# again, which the recorder refuses. So it is no longer a wait for the service:
# the job ends now as a draft that names exactly that cause.


@pytest.mark.parametrize("stage", LAYERS)
def test_a_timed_out_paid_call_ends_the_job_as_a_draft_and_is_never_retried(hooks, stage):
    sent = []

    class Slow(SchemaDrivenProvider):
        async def call_with_tool(self, req):
            sent.append(req.generation_stage)
            if req.generation_stage == stage:
                raise TimeoutError("deadline")
            return await super().call_with_tool(req)

    outcome = _run(Slow(hooks=hooks))
    assert outcome.failure == "llm_timeout"
    assert sent.count(stage) == 1, sent
    assert outcome.paid_call_failed == stage
    assert doctor_draft.resolution(outcome) == fp.DOCTOR_DRAFT  # delivered, not waited
    assert outcome.artifact is not None
    assert outcome.artifact["draft"]["cause"] == doctor_draft.AI_REQUEST_FAILED


# ── the resolution table: every kind waits or is delivered, none fails ─────


def test_every_failure_kind_waits_or_is_delivered():
    assert fp.every_failure_has_a_resolution()


def test_the_job_bounds_are_delivered_not_waited():
    # The spend reservation is the job's absolute bound: delivered, never waited.
    assert fp.resolution_for(fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED, "GENERATION_SPEND_CAP_REACHED") == fp.DOCTOR_DRAFT
    # Three-call contract (owner, 2026-10-09): the physical cap is the job's whole
    # life, never renewed by a wait, so reaching it is delivered, not waited.
    assert fp.resolution_for(fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED, "PHYSICAL_CALL_CAP_REACHED") == fp.DOCTOR_DRAFT
    for code in ("DATABASE_UNAVAILABLE", "CONTRACT_CHANGED", "CANDIDATE_RECOVERY_EXHAUSTED"):
        assert fp.resolution_for(fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED, code) == fp.AWAIT_SERVICE


def test_every_draft_cause_has_four_languages():
    for cause in doctor_draft.DRAFT_CAUSES:
        texts = [review_detail(cause, language) for language in LANGUAGES]
        assert all(texts), cause
        assert len(set(texts)) == 4, cause


# ── provider-side internal causes, by the code the call raised ──────────────


class _Coded(RuntimeError):
    def __init__(self, code):
        super().__init__("PRIVATE INPUT ECHO")
        self.code = code


def _raising_at(hooks, stage, exc):
    class Raising(SchemaDrivenProvider):
        async def call_with_tool(self, req):
            if req.generation_stage == stage:
                raise exc
            return await super().call_with_tool(req)

    return Raising(hooks=hooks)


@pytest.mark.parametrize(
    "code,cause",
    [
        ("GENERATION_SPEND_CAP_REACHED", doctor_draft.JOB_LIMIT),  # d26
        ("LLM_POSTPROCESSING_ERROR", doctor_draft.SERVICE_FAULT),  # d24
        ("UNLEDGERED_DISPATCH", doctor_draft.SERVICE_FAULT),  # d24
        ("LOGICAL_CALL_CONTRACT_REFUSED", doctor_draft.SERVICE_FAULT),  # d24
    ],
)
def test_a_job_bound_or_service_fault_is_delivered_with_what_is_verified(hooks, code, cause):
    outcome = _run(_raising_at(hooks, "verify_complete_artifact", _Coded(code)))
    assert outcome.artifact["draft"]["technical_code"] == code
    generated = assert_delivered_as_draft(outcome, cause=cause)
    assert "PRIVATE INPUT ECHO" not in generated.plan.model_dump_json()
    # Layer 1's checked facts are what is valid; no authored plan content is.
    assert generated.plan.case_facts


def test_an_unclassified_error_is_a_draft_and_an_operator_alert(hooks, caplog):  # d3
    with caplog.at_level("ERROR"):
        outcome = _run(_raising_at(hooks, "author_grounded_rehabilitation_plan", RuntimeError("x")))
    assert outcome.failure == "unclassified_technical_failure"
    assert_delivered_as_draft(outcome, cause=doctor_draft.SERVICE_FAULT)
    alerts = [r.getMessage() for r in caplog.records if "plan_generation_operator_alert" in r.getMessage()]
    assert alerts and "code=GENERATION_SERVICE_FAULT" in alerts[0] and "stage=author" in alerts[0]


@pytest.mark.parametrize(
    "stage,layer",
    [
        ("assess_patient_context", "ASSESS"),
        ("author_grounded_rehabilitation_plan", "AUTHOR"),
        ("verify_complete_artifact", "VERIFY"),
    ],
)
def test_a_context_overflow_tells_the_doctor_which_part_did_not_fit(hooks, stage, layer):  # d27, OM-81
    from app.features.plan_generation.domain.errors import ContextOverflowError

    exc = ContextOverflowError("too large", stage=stage, input_tokens=912345, limit_tokens=400000)
    outcome = _run(_raising_at(hooks, stage, exc))
    cause = f"{doctor_draft.CONTEXT_CAPACITY}_{layer}"
    generated = assert_delivered_as_draft(outcome, cause=cause)
    detail = generated.plan.findings[0].detail
    assert "912345" in detail and "400000" in detail
    assert outcome.artifact["plan"]["abstention_reason"] == detail
    assert outcome.artifact["draft"]["context_overflow"]["input_tokens"] == 912345


def test_a_second_truncation_is_an_output_limit_draft(hooks):  # d2
    from app.features.plan_generation.domain.errors import ToolCallMissingError

    outcome = _run(
        _raising_at(hooks, "author_grounded_rehabilitation_plan", ToolCallMissingError("cut", code="LLM_TRUNCATED"))
    )
    assert_delivered_as_draft(outcome, cause=doctor_draft.OUTPUT_LIMIT)


def test_a_registry_binding_gap_is_a_draft(hooks, monkeypatch):  # d16
    from app.features.plan_generation.application import candidate_pipeline

    monkeypatch.setattr(candidate_pipeline, "registry_binding_problems", lambda body: ["no exercise bound"])
    outcome = _run(SchemaDrivenProvider(hooks=hooks))
    assert outcome.failure == "registry_binding_missing"
    assert_delivered_as_draft(outcome, cause=doctor_draft.REGISTRY_BINDING)


def test_an_unresolved_label_line_is_a_privacy_draft_and_nothing_is_sent(hooks, monkeypatch):  # d23
    from app.features.plan_generation.domain import patient_label_ambiguity

    monkeypatch.setattr(patient_label_ambiguity, "unresolved_label_keys", lambda *a, **k: ["case:1"])
    provider = SchemaDrivenProvider(hooks=hooks)
    outcome = _run(provider)
    assert outcome.failure == "source_preparation_unresolved" and outcome.physical_calls == 0
    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.PRIVACY_WITHHELD)
    assert generated.plan.case_facts == []
