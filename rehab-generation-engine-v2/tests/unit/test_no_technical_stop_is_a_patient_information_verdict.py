"""No technical stop is ever told to the doctor as a verdict about the patient.

The plan verdict is the one word the doctor's queue, inbox badge, review tile
and progress screen read first. `insufficient_information` says "the case lacks
data required to prescribe safely" (entities.Verdict). Every doctor draft whose
cause lay in the service - an unusable model answer, a verification shortfall,
a privacy stop, a library binding gap, a context or output limit, the job's
processing limit, a service fault, an outage or a source-permission hold - was
stamped with it (doctor_draft._verdict's fall-through), because the verdict
vocabulary had no technical value: staging job 05d9d0e9 (2026-10-09) told the
doctor the patient's information was insufficient while openFDA was refused for
want of a permission grant.

Every draft cause now has exactly one verdict class, and a technical cause
reaches the doctor as `technical_interruption`. Only the case's own clinical
question may carry a patient-information verdict.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application import doctor_draft as dd
from app.features.plan_generation.application.pipeline.outcome import CandidateOutcome
from app.features.plan_generation.domain.entities import GeneratedPlan

PATIENT_INFORMATION_VERDICTS = {"insufficient_information", "contraindicated"}
TECHNICAL_VERDICT = "technical_interruption"

# The cause classes, stated here independently of the module so that a cause
# added without a decided class fails this file (test below), not a screen.
CLINICAL = {dd.CLINICAL_QUESTION, dd.ACUTE_UNDER_PRIVACY}
EVIDENCE = {dd.EVIDENCE_UNAVAILABLE}
TECHNICAL = {
    dd.MODEL_OUTPUT_UNUSABLE,
    dd.VERIFICATION_INCOMPLETE,
    dd.PRIVACY_WITHHELD,
    dd.REGISTRY_BINDING,
    dd.CONTEXT_CAPACITY + "_ASSESS",
    dd.CONTEXT_CAPACITY + "_AUTHOR",
    dd.CONTEXT_CAPACITY + "_VERIFY",
    dd.OUTPUT_LIMIT,
    dd.JOB_LIMIT,
    # The step was never sent: the environment's shared spend authorization refused it
    # (staging 2026-10-17, jobs bfeaf29f/5aa1d9d1) — the service's state, never the patient's.
    dd.SPEND_AUTHORIZATION,
    dd.SERVICE_FAULT,
    "GENERATION_DRAFT_SOURCE_PERMISSION",
    "GENERATION_DRAFT_SERVICE_UNAVAILABLE",
    # One of the three paid requests failed at the provider (owner, 2026-10-09:
    # no retries): the service's fault, never a statement about the patient.
    "GENERATION_DRAFT_AI_REQUEST_FAILED",
}
# A verified remainder keeps the author's non-abstaining verdict (caution).
REMAINDER = {dd.PLAN_INCOMPLETE}


def test_every_draft_cause_has_a_decided_class():
    assert CLINICAL | EVIDENCE | TECHNICAL | REMAINDER == set(dd.DRAFT_CAUSES)


def test_the_module_decides_every_cause_explicitly_never_by_fallback():
    """The module's own table names every cause but the verified remainder (which
    keeps the author's verdict); none is left to `_verdict`'s default."""
    assert set(dd._VERDICT_BY_CAUSE) | REMAINDER == set(dd.DRAFT_CAUSES)
    assert {c for c, v in dd._VERDICT_BY_CAUSE.items() if v == TECHNICAL_VERDICT} == TECHNICAL


def _draft_for(monkeypatch, cause: str) -> dict:
    """The funnel's own draft for a stop whose typed cause is `cause`."""
    monkeypatch.setattr(dd, "draft_cause", lambda outcome: cause)
    outcome = CandidateOutcome(disposition="TECHNICAL_FAILURE", artifact=None, failure="invalid_json")
    return dd.deliver_stop_as_draft(
        outcome, target_language="en", subject={"job_id": "j"}, policy_version="v", policy_hash="h",
    ).artifact


@pytest.mark.parametrize("cause", sorted(TECHNICAL))
def test_a_technical_cause_is_never_a_patient_information_verdict(monkeypatch, cause):
    plan = _draft_for(monkeypatch, cause)["plan"]
    assert plan["verdict"] not in PATIENT_INFORMATION_VERDICTS, (cause, plan["verdict"])
    assert plan["verdict"] == TECHNICAL_VERDICT, (cause, plan["verdict"])
    # Still the plan contract's fail-closed shape: abstaining, no phases, never actionable.
    generated = GeneratedPlan.model_validate(plan)
    assert generated.verdict.abstains and generated.phases == [] and not generated.is_actionable


@pytest.mark.parametrize("cause", sorted(EVIDENCE))
def test_an_empty_evidence_search_stays_evidence_unavailable(monkeypatch, cause):
    assert _draft_for(monkeypatch, cause)["plan"]["verdict"] == "evidence_unavailable"


@pytest.mark.parametrize("cause", sorted(CLINICAL))
def test_the_cases_own_question_keeps_its_clinical_verdict(monkeypatch, cause):
    assert _draft_for(monkeypatch, cause)["plan"]["verdict"] in PATIENT_INFORMATION_VERDICTS | {"evidence_unavailable"}


def test_the_live_trace_hold_is_a_technical_verdict():
    """Staging 05d9d0e9's shape: the deadline spent behind the permission hold."""
    outcome = CandidateOutcome(disposition="TECHNICAL_FAILURE", artifact=None, failure="llm_timeout")
    outcome.technical_failure = {"code": "GENERATION_DEADLINE_REACHED"}
    outcome.reached_steps = ["prepare_case", "assess_patient_context"]
    artifact = dd.deliver_stop_as_draft(
        outcome, target_language="en", subject={"job_id": "j"}, policy_version="v", policy_hash="h",
        held_for={"code": "SOURCE_PERMISSION_REQUIRED", "stopped_at_step": "retrieve_evidence", "waits": 2},
    ).artifact
    assert artifact["plan"]["verdict"] == TECHNICAL_VERDICT


def test_the_author_can_never_choose_the_technical_verdict():
    """A technical stop is the server's to state: the authored schema's verdict
    vocabulary is unchanged, so the author cannot emit it and no prompt changed."""
    from app.features.plan_generation.application.llm_functions import (
        DELIVERED_PLAN_SCHEMA, GROUNDED_REHAB_PLAN_SCHEMA,
    )

    authored = ["proceed", "caution", "insufficient_information", "contraindicated", "evidence_unavailable"]
    assert DELIVERED_PLAN_SCHEMA["properties"]["verdict"]["enum"] == authored
    assert GROUNDED_REHAB_PLAN_SCHEMA["properties"]["plan"]["properties"]["verdict"]["enum"] == authored


def test_every_abstaining_verdict_is_refused_for_approval_until_the_doctor_writes_a_plan():
    """One source of truth: the approval gate's abstaining set is the domain's."""
    from app.features.plan_generation.application.approval_use_case import _result_abstains
    from app.features.plan_generation.domain.entities import Verdict

    for verdict in Verdict:
        abstains, _ = _result_abstains({"verdict": verdict.value, "abstention_reason": "x"})
        assert abstains == verdict.abstains, verdict
    assert Verdict(TECHNICAL_VERDICT).abstains
