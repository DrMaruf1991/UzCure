"""GENERATE BROADLY -> WARN PRECISELY -> REVIEW WHEN TRULY NECESSARY.

Owner rule, 2026-09-29/30: a clinical concern raised by the first call never
ends a run without a plan. Before this change any acute finding, contradiction,
missing stability fact or model-proposed HOLD stopped at layer 1 with one
physical call and no artifact (`needs_clinician_input`), so a doctor whose
case history mentioned an acute event received a question and nothing to
review.

What stays exactly as strict:
- a current acute condition the first call judged PRESENT cannot reach the
  patient: approval is refused until the doctor records that the care state
  permits activation;
- the model can never soften the gate: a PRESENT finding with a PROCEED
  proposal is still an acute review;
- privacy stops still stop before any plan exists.

No test reads clinical words in code: the state comes from the first call's own
contextual reading (PRESENT / UNCERTAIN / ABSENT), which is where "history of
acute stroke 6 months ago" and "no acute cardiopulmonary abnormality" are
interpreted.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import replace

import pytest

from app.features.plan_generation.application import safety_review as sr
from app.features.plan_generation.application.approval_use_case import (
    ApprovePlanUseCase,
    EditPlanUseCase,
)
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.llm_functions import LLMFunction
from app.features.plan_generation.domain import (
    ApprovalDecision,
    ApprovalDecisionKind,
    JobNotApprovable,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_a_plan_without_exercises_is_never_approved import _ack, _complete
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import (
    _Repo,
    _Writer,
    _decision,
)
from tests.never_fail_support import no_authored_content

# Case text full of acute vocabulary that is historical, negated or resolved.
# Nothing in the server may react to these words; only the first call's reading.
ALARMING_WORDS_CASE = (
    "History of acute ischemic stroke 6 months ago with residual left arm weakness. "
    "Chest X-ray: no acute cardiopulmonary abnormality. Previous chest pain resolved "
    "after treatment in 2024. ICU stay after the stroke. Now walking with a cane, "
    "wants to return to gardening."
)


def _pipeline(provider) -> CandidatePipeline:
    return CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )


def _run(provider, case=ALARMING_WORDS_CASE):
    return asyncio.run(
        _pipeline(provider).run(case_text=case, target_language="en", source_ids=["src-1", "src-2"])
    )


def _assess_with(**changes):
    def hook(req, value):
        value = candidate_hooks.assess(req, value)
        value.update(deepcopy(changes))
        return value

    return {**candidate_hooks.HOOKS, "assess_patient_context": hook}


THREE = (
    LLMFunction.ASSESS_PATIENT_CONTEXT.value,
    LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value,
    LLMFunction.VERIFY_COMPLETE_ARTIFACT.value,
)


# ── generation is never refused for a clinical concern ─────────────────────


def test_a_current_acute_finding_still_generates_the_full_plan_with_an_acute_review():
    hooks = _assess_with(
        acute_findings=[
            {"rule_id": "active_chest_pain_at_rest", "state": "PRESENT", "source_ids": ["src-1"]}
        ],
        proposed_disposition="BLOCK",
        disposition_reason="Chest pain at rest today, not yet evaluated.",
    )
    provider = SchemaDrivenProvider(hooks=hooks)
    outcome = _run(provider)

    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.artifact is not None, "the doctor gets the complete plan"
    assert outcome.logical_stages == THREE
    review = outcome.artifact["safety_review"]
    assert review["state"] == sr.ACUTE_ACTIVATION_REVIEW
    assert review["activation_review_required"] is True
    assert review["reason"] == "Chest pain at rest today, not yet evaluated."
    assert [c["rule_id"] for c in review["concerns"]] == ["active_chest_pain_at_rest"]
    assert any(f.get("kind") == "clinical_safety_review" for f in outcome.findings)


def test_the_model_cannot_soften_a_present_finding_into_a_normal_plan():
    hooks = _assess_with(
        acute_findings=[{"rule_id": "suspected_dvt", "state": "PRESENT", "source_ids": ["src-1"]}],
        proposed_disposition="PROCEED",
    )
    outcome = _run(SchemaDrivenProvider(hooks=hooks))
    assert outcome.artifact["safety_review"]["state"] == sr.ACUTE_ACTIVATION_REVIEW


def test_an_uncertain_finding_is_doctor_attention_not_an_emergency():
    hooks = _assess_with(
        acute_findings=[
            {"rule_id": "possible_orthostatic_hypotension", "state": "UNCERTAIN", "source_ids": ["src-1"]}
        ],
        proposed_disposition="HOLD",
    )
    outcome = _run(SchemaDrivenProvider(hooks=hooks))
    assert outcome.artifact is not None and outcome.logical_stages == THREE
    review = outcome.artifact["safety_review"]
    assert review["state"] == sr.DOCTOR_ATTENTION
    assert review["activation_review_required"] is False


def test_missing_stability_facts_generate_with_doctor_attention():
    hooks = _assess_with(
        data_quality={
            "missing_required_facts": ["current medication list"],
            "blocking_missing_facts": ["anticoagulation status"],
            "contradictions": [],
        },
        proposed_disposition="HOLD",
    )
    outcome = _run(SchemaDrivenProvider(hooks=hooks))
    assert outcome.artifact is not None
    review = outcome.artifact["safety_review"]
    assert review["state"] == sr.DOCTOR_ATTENTION
    assert review["blocking_missing_facts"] == ["anticoagulation status"]


def test_historical_negated_and_resolved_terminology_is_a_normal_plan():
    """The words are in the case; the first call read them as not current."""
    hooks = _assess_with(
        acute_findings=[
            {"rule_id": "prior_ischemic_stroke", "state": "ABSENT", "source_ids": ["src-1"]}
        ],
        proposed_disposition="PROCEED",
    )
    outcome = _run(SchemaDrivenProvider(hooks=hooks))
    assert outcome.disposition == "PROCEED"
    assert outcome.artifact["safety_review"]["state"] == sr.NORMAL
    assert outcome.artifact["safety_review"]["concerns"] == []


def test_the_author_is_told_the_review_state_and_writes_for_it():
    import json

    seen: list[str] = []

    def author(req, value):
        seen.append((req.user_message or "") + json.dumps(req.system or [], ensure_ascii=False))
        return candidate_hooks.HOOKS["author_grounded_rehabilitation_plan"](req, value)

    hooks = _assess_with(
        acute_findings=[{"rule_id": "sepsis_suspected", "state": "PRESENT", "source_ids": ["src-1"]}],
        proposed_disposition="BLOCK",
    )
    hooks["author_grounded_rehabilitation_plan"] = author
    _run(SchemaDrivenProvider(hooks=hooks))
    assert seen, "the plan was authored"
    assert "clinical_safety_review" in seen[0] and sr.ACUTE_ACTIVATION_REVIEW in seen[0]
    assert "sepsis_suspected" in seen[0]


def test_a_redacted_identifier_echo_beside_an_acute_signal_still_plans_for_review():
    """NEVER-FAIL d6 (B2B): the residual identifier is redacted (nothing unredacted
    is sent) and the plan is generated for the acute review, as any acute case is.
    The stop that still stands when redaction cannot clear the echo is pinned in
    test_identifier_subfields_are_quarantined_not_fatal.py."""
    import json

    from tests.unit.test_codex_candidate_findings_wave2_2026_09_05 import run
    from tests.unit.test_identifier_subfields_are_quarantined_not_fatal import (
        _assess_with_identifier_rows,
    )

    def assessment(req, value):
        value = _assess_with_identifier_rows(req, value)
        value["evidence_queries"][0]["condition"] = "retired teacher rehabilitation"
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": "PRESENT", "source_ids": ["src-1"]}
        ]
        return value

    outcome, provider = run(assess=assessment)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert outcome.safety_review.get("state") not in (None, "", "NORMAL")
    for req in provider.requests[1:]:
        assert "retired teacher" not in (req.user_message or "") + json.dumps(req.system or [], ensure_ascii=False)


# ── the state machine itself holds no clinical vocabulary ───────────────────


@pytest.mark.parametrize(
    ("findings", "proposed", "expected"),
    [
        ([], "PROCEED", sr.NORMAL),
        ([{"rule_id": "x", "state": "ABSENT"}], "PROCEED", sr.NORMAL),
        ([{"rule_id": "x", "state": "UNCERTAIN"}], "PROCEED", sr.DOCTOR_ATTENTION),
        ([{"rule_id": "x", "state": "CONTRADICTED"}], "PROCEED", sr.DOCTOR_ATTENTION),
        ([], "HOLD", sr.DOCTOR_ATTENTION),
        ([{"rule_id": "x", "state": "PRESENT"}], "PROCEED", sr.ACUTE_ACTIVATION_REVIEW),
        ([], "BLOCK", sr.ACUTE_ACTIVATION_REVIEW),
    ],
)
def test_the_state_comes_only_from_the_first_calls_reading(findings, proposed, expected):
    assert (
        sr.classify(acute_findings=findings, proposed_disposition=proposed, gate_disposition="PROCEED")
        == expected
    )


def test_the_module_contains_no_clinical_keyword_or_disease_list():
    import inspect

    source = inspect.getsource(sr).lower()
    code = "\n".join(line for line in source.splitlines() if not line.strip().startswith("#"))
    # Strip the module docstring, which explains the rule in prose.
    code = code.split('"""', 2)[-1]
    for word in ("stroke", "infarct", "chest pain", "sepsis", "fracture", "icu", "trauma"):
        assert word not in code, word


# ── patient activation is held until the doctor decides ─────────────────────


def _acute_plan() -> dict:
    fixture = _complete()
    plan = candidate_hooks.delivered_plan(["EX-1"])
    plan["plan_metadata"].update(fixture["plan_metadata"])
    plan["phases"][0].update(phase_name="Early", goal="Reduce pain")
    for key in ("safety_alerts",):
        plan[key] = deepcopy(fixture[key])
    plan["__meta"] = deepcopy(fixture["__meta"])
    plan["__meta"]["artifact"] = {
        "safety_review": {
            "state": sr.ACUTE_ACTIVATION_REVIEW,
            "activation_review_required": True,
            "reason": "Chest pain at rest today.",
            "concerns": [{"rule_id": "active_chest_pain_at_rest", "state": "PRESENT"}],
        }
    }
    return plan


class _EditRepo(_Repo):
    async def update_result(
        self, *, job_id, doctor_id, clinic_id, result, expected_edit_count=None, counts_as_edit=True
    ):
        self.updated = result
        self.rec = replace(
            self.rec, result=result, edit_count=self.rec.edit_count + (1 if counts_as_edit else 0)
        )
        return self.rec.edit_count


class _CurrentEditRepo(_EditRepo):
    """Synthetic approval fixtures explicitly supply the current presentation contract."""
    def __init__(self, result, edit_count=2):
        from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
        super().__init__(current_presentations(result), edit_count)


def _edit(edited, repo):
    return ApprovalDecision(
        job_id="job1", doctor_id=1, clinic_id=1, kind=ApprovalDecisionKind.EDIT, note="edit",
        edited_result=edited, expected_edit_count=repo.rec.edit_count,
        edited_language="en", expected_master_revision=_decision(repo).expected_master_revision,
    )


def test_an_acute_flagged_plan_cannot_be_approved_before_the_activation_decision():
    repo, writer = _CurrentEditRepo(_acute_plan()), _Writer()
    assert sr.acute_review_awaiting_doctor(repo.rec.result) is True
    with pytest.raises(JobNotApprovable, match="acute"):
        asyncio.run(
            ApprovePlanUseCase(repo, writer).execute(
                _decision(repo, expected_edit_count=repo.rec.edit_count, finding_dispositions=_ack(),
                          media_accepted_without_video=("phases.0.exercises.0",))
            )
        )
    assert not repo.claimed and writer.written is None


def test_the_doctors_activation_decision_is_recorded_and_the_warning_is_kept():
    # Regression: this historical review body omits language while its master
    # names English. Canonical normalization must precede permission binding.
    repo, writer = _CurrentEditRepo(_acute_plan()), _Writer()
    assert "output_language" not in repo.rec.result
    edited = deepcopy(repo.rec.result)
    edited.pop("__meta")
    edited["plan_metadata"][sr.ACUTE_REVIEW_FLAG] = {
        "decision": sr.ACTIVATION_PERMITTED,
        "note": "Evaluated in clinic; ECG normal, pain was musculoskeletal.",
    }
    out = asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    stored = repo.updated
    decision = stored["__meta"]["acute_review"]
    assert decision["decision"] == sr.ACTIVATION_PERMITTED
    assert decision["doctor_id"] == 1 and decision["revision"] == out.edit_count
    assert decision["note"].startswith("Evaluated in clinic")
    # The flag is not plan content; the signed warning is never rewritten.
    assert sr.ACUTE_REVIEW_FLAG not in stored["plan_metadata"]
    assert stored["__meta"]["artifact"]["safety_review"]["state"] == sr.ACUTE_ACTIVATION_REVIEW
    assert sr.acute_review_awaiting_doctor(stored) is False
    # Explicit synthetic presentation prerequisite for this review-binding test.
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
    repo.rec = replace(repo.rec, result=current_presentations(repo.rec.result))
    result = asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(
            _decision(repo, expected_edit_count=repo.rec.edit_count, finding_dispositions=_ack(),
                      media_accepted_without_video=("phases.0.exercises.0",))
        )
    )
    assert result.status == "approved" and writer.written is not None


def test_a_decision_without_a_note_is_refused():
    repo = _CurrentEditRepo(_acute_plan())
    edited = deepcopy(repo.rec.result)
    edited.pop("__meta")
    edited["plan_metadata"][sr.ACUTE_REVIEW_FLAG] = {"decision": sr.ACTIVATION_PERMITTED, "note": "  "}
    with pytest.raises(JobNotApprovable, match="note"):
        asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))


def test_a_plan_without_an_acute_review_is_not_gated():
    repo, writer = _CurrentEditRepo(_complete()), _Writer()
    assert sr.acute_review_awaiting_doctor(repo.rec.result) is False
    out = asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(
            _decision(repo, expected_edit_count=repo.rec.edit_count, finding_dispositions=_ack())
        )
    )
    assert out.status == "approved"


def test_a_later_edit_resending_the_flag_does_not_rewrite_the_decision():
    repo = _CurrentEditRepo(_acute_plan())
    first = deepcopy(repo.rec.result)
    first.pop("__meta")
    first["plan_metadata"][sr.ACUTE_REVIEW_FLAG] = {"decision": sr.ACTIVATION_PERMITTED, "note": "First assessment."}
    asyncio.run(EditPlanUseCase(repo).execute(_edit(first, repo)))
    recorded = deepcopy(repo.updated["__meta"]["acute_review"])
    again = deepcopy(repo.rec.result)
    again["plan_metadata"][sr.ACUTE_REVIEW_FLAG] = {"decision": sr.ACTIVATION_PERMITTED, "note": "Changed."}
    again["__meta"]["acute_review"] = {"decision": "FORGED", "note": "client"}
    asyncio.run(EditPlanUseCase(repo).execute(_edit(again, repo)))
    assert repo.updated["__meta"]["acute_review"] == recorded
    assert sr.ACUTE_REVIEW_FLAG not in repo.updated["plan_metadata"]


# ── live staging, 30 Sep 2026: jobs for "current chest pain at rest, radiating,
# sweating, not evaluated" (en) and "new calf swelling after surgery,
# anticoagulant stopped" (uz-cyrl) came back with the finding UNCERTAIN, which
# the first call used for diagnostic certainty (ACS / DVT not confirmed), and
# were classified DOCTOR_ATTENTION: no activation hold for a current,
# unevaluated acute concern. Whether a concern is CURRENT is a separate reading
# from how certain its diagnosis is; the contract now carries both. ──


@pytest.mark.parametrize("state", ["UNCERTAIN", "PRESENT"])
def test_a_current_unresolved_concern_is_an_acute_review_whatever_the_diagnostic_certainty(state):
    findings = [{"rule_id": "acute_coronary_syndrome", "state": state, "currency": "CURRENT_UNRESOLVED"}]
    assert (
        sr.classify(acute_findings=findings, proposed_disposition="HOLD", gate_disposition="HOLD")
        == sr.ACUTE_ACTIVATION_REVIEW
    )


@pytest.mark.parametrize("currency", ["RESOLVED_OR_HISTORICAL", "NEGATED"])
def test_a_historical_or_negated_mention_raises_no_concern(currency):
    findings = [{"rule_id": "ischemic_stroke", "state": "PRESENT", "currency": currency}]
    assert (
        sr.classify(acute_findings=findings, proposed_disposition="PROCEED", gate_disposition="PROCEED")
        == sr.NORMAL
    )
    review = sr.build_safety_review(
        assessment={"acute_findings": findings, "proposed_disposition": "PROCEED"},
        gate_disposition="PROCEED",
    )
    assert review["concerns"] == []


def test_an_unclear_currency_is_doctor_attention():
    findings = [{"rule_id": "syncope", "state": "UNCERTAIN", "currency": "UNCLEAR"}]
    assert (
        sr.classify(acute_findings=findings, proposed_disposition="HOLD", gate_disposition="HOLD")
        == sr.DOCTOR_ATTENTION
    )


def test_the_first_call_is_asked_for_currency_separately_from_certainty():
    from app.features.plan_generation.application.llm_functions import (
        ASSESS_PATIENT_CONTEXT_PROMPT,
        PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
    )

    item = PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["acute_findings"]["items"]
    assert set(item["properties"]["currency"]["enum"]) == {
        "CURRENT_UNRESOLVED", "RESOLVED_OR_HISTORICAL", "NEGATED", "UNCLEAR"
    }
    assert "currency" in ASSESS_PATIENT_CONTEXT_PROMPT


# Live staging uz-cyrl job: disposition_reason came back in Uzbek LATIN script
# ("Bugun ertalabdan boshlangan chap boldir shishi ...") on a Cyrillic plan.


# It is no longer rendered by letter substitution (ledger DPB-1): that guess
# cannot tell Uzbek Latin from English and turned an English acute concern into
# Cyrillic nonsense. The source-bound author/verifier localization supplies the
# plan's language; tests/unit/test_uzbek_script_conversion_is_orthography_not_guesswork.py
# pins that the record keeps the first call's own words.


def test_cyrillic_prose_and_other_languages_are_left_exactly_as_written():
    for lang, text in (("uz-cyrl", "Бугун эрталабдан"), ("en", "Chest pain today"), ("uz", "Bugun ertalab")):
        review = sr.build_safety_review(
            assessment={"acute_findings": [], "proposed_disposition": "HOLD", "disposition_reason": text},
            gate_disposition="HOLD",
            target_language=lang,
        )
        assert review["reason"] == text and review["script_converted"] is False


def test_the_policy_gate_does_not_hold_on_a_historical_or_negated_mention():
    from app.features.plan_generation.policy import engine
    from app.features.plan_generation.policy.bundle import bundle_from_payload

    bundle = bundle_from_payload(BENCH_POLICY_PAYLOAD)
    for currency, expected in (("RESOLVED_OR_HISTORICAL", "PROCEED"), ("NEGATED", "PROCEED"), ("CURRENT_UNRESOLVED", "HOLD")):
        findings, disposition = engine.evaluate_acute_findings(
            bundle, [{"rule_id": "unknown-to-bundle", "state": "UNCERTAIN", "currency": currency}]
        )
        assert disposition == expected, currency
