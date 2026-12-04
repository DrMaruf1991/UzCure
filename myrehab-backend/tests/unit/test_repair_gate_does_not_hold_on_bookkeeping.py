"""The one bounded repair runs when it can help, and holds only when it cannot.

Staging job d997a4cd (build 42928ad, 2026-09-06): eleven rejected claims, ten
of them repairable; one CONTRADICTED verdict carried an exact repair
instruction, and two rejected author sentences sat beneath the `safety_alerts`
leaf. The gate cancelled the repair for both reasons and the routine case was
held. These tests pin the corrected gate on the offline bench: no provider,
PubMed or database call is made.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.function_router import needs_repair
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASE = (
    "58-year-old man, nine days after right total knee arthroplasty. Flexion 0-85, "
    "extension lag 5 degrees, walking 60 metres with two crutches. Metformin, "
    "amlodipine, rivaroxaban day 9 of 14. Mild dizziness on standing."
)


def _pipeline(provider) -> CandidatePipeline:
    return CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )


def _run(provider, steps: list[str] | None = None):
    async def report(step: str) -> None:
        if steps is not None:
            steps.append(step)

    return asyncio.run(
        _pipeline(provider).run(
            case_text=CASE, target_language="en", source_ids=["src-1", "src-2"], report_progress=report
        )
    )


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    return dict(candidate_hooks.HOOKS)


def _echo_replace(req, value):
    """A repair that replaces each rejected leaf with its own authored value."""
    value = candidate_hooks.repair(req, value)
    claims = json.loads(req.user_message or "{}").get("claims") or []
    patches = []
    for claim in claims:
        text = str(claim.get("text") or "")
        marker = "Plan leaf as authored: "
        if text.startswith(marker):
            patches.append(
                {
                    "claim_path": claim["claim_path"],
                    "action": "REPLACE",
                    "plan_value_json": text[len(marker):],
                    "preserved_reason_codes": [],
                }
            )
        else:
            patches.append(
                {
                    "claim_path": claim["claim_path"],
                    "action": "REPLACE",
                    "text": text,
                    "provenance": claim.get("provenance") or {},
                    "preserved_reason_codes": [],
                }
            )
    value["patches"] = patches
    return value


# ── needs_repair: the policy in one function ──


def test_an_instruction_bearing_contradiction_is_repairable_once():
    verdicts = [
        {"claim_path": "safety_alerts", "verdict": "CONTRADICTED", "repairable": False,
         "repair_instruction": "Change the alert to stop for pain that increases during exercise."},
        {"claim_path": "phases.0.duration", "verdict": "UNSUPPORTED", "repairable": True,
         "repair_instruction": "State the interval as a scheduling convention."},
    ]
    call, why, paths = needs_repair(verdicts)
    # An explicit repairable=false is respected FOR THAT CLAIM: it is not sent.
    # Since 2026-09-07 it no longer cancels the repair of the claim beside it.
    assert call is True
    assert paths == ["phases.0.duration"]
    assert "safety_alerts" not in paths
    verdicts[0]["repairable"] = True
    call, why, paths = needs_repair(verdicts)
    assert call is True and set(paths) == {"safety_alerts", "phases.0.duration"}


def test_insufficient_information_stays_unrepairable_even_with_an_instruction():
    """Missing support cannot be repaired from a context that lacks it."""
    call, why, paths = needs_repair([
        {"claim_path": "phases.0.exercises.0", "verdict": "INSUFFICIENT_INFORMATION", "repairable": True,
         "repair_instruction": "Provide the clinician-approved dose or supporting supplied evidence."},
    ])
    assert call is False and paths == []


def test_a_contradiction_without_an_instruction_is_withheld_and_the_rest_repaired():
    """It is never repaired; since 2026-09-07 it also stops cancelling the repair
    of the claims beside it (staging job cd3d6c98)."""
    verdicts = [
        {"claim_path": "phases.0.exercises.0", "verdict": "CONTRADICTED", "repairable": False, "repair_instruction": ""},
        {"claim_path": "phases.0.duration", "verdict": "UNSUPPORTED", "repairable": True, "repair_instruction": "x"},
    ]
    call, why, paths = needs_repair(verdicts)
    assert call is True
    assert paths == ["phases.0.duration"], "the contradiction is not sent for repair"
    assert "unrepairable" in why


# ── the pipeline: sentences beneath a leaf, and the repaired run proceeds ──


def test_a_rejected_sentence_beneath_a_leaf_does_not_cancel_the_repair(hooks):
    """The leaf is repaired, the sentence is withheld, the run proceeds."""
    seen = {"rounds": 0}

    def reject(req, value):
        value = candidate_hooks.verify(req, value)
        seen["rounds"] += 1
        if seen["rounds"] > 1:
            return value  # the recheck: everything the repair changed is SUPPORTED
        rows = value["verdicts"]
        leaf = next((r for r in rows if r["claim_path"] == "safety_alerts"), None)
        assert leaf is not None, "the server asks about the required section as a leaf"
        leaf.update(verdict="CONTRADICTED", repairable=True,
                    repair_instruction="Change the alert to stop for pain that increases during exercise.")
        # An author sentence filed BENEATH a leaf, rejected on provenance.
        # This used to use `safety_alerts.0`; since 2026-09-06 a clinical list
        # is enumerated one leaf per item, so that path is now a leaf itself
        # and refusing it withholds an alert rather than a sentence. The
        # sentence here sits beneath the exercise leaf instead, which is what
        # the case was always about.
        sentence = dict(rows[0])
        sentence.update(claim_path="phases.0.exercises.0.instructions", verdict="UNSUPPORTED", repairable=True,
                        reason_codes=["PROVENANCE_INCOMPLETE"], source_ids=[],
                        repair_instruction="Add fact-32 to the claim provenance.")
        rows.append(sentence)
        seen["child"] = "phases.0.exercises.0.instructions"
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": reject, "repair_rejected_artifact_paths": _echo_replace})
    steps: list[str] = []
    outcome = _run(provider, steps)
    repairs = [c for c in provider.calls if c.stage == "repair_rejected_artifact_paths"]
    assert len(repairs) == 1, "the bounded repair ran exactly once"
    logical_and_repair = {"assess_patient_context", "author_grounded_rehabilitation_plan",
                          "verify_complete_artifact", "repair_rejected_artifact_paths",
                          "recheck_repaired_artifact_paths"}
    assert [step for step in steps if step in logical_and_repair] == [
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
        "repair_rejected_artifact_paths",
        "recheck_repaired_artifact_paths",
    ], "repair and independent recheck remain substates inside logical verification"
    assert outcome.repair_used is True
    assert "safety_alerts" in outcome.repaired_paths
    assert seen["child"] in outcome.withheld_paths, "the sentence is withheld, not repaired"
    assert seen["child"] not in outcome.repaired_paths
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.artifact is not None
    assert outcome.logical_stages[-1] == "verify_complete_artifact", "the repair is not a fourth layer"
    assert len(outcome.logical_stages) == 3


def test_a_claim_the_repair_cannot_rescue_is_withheld_and_delivery_is_refused(hooks):
    """THE SAFETY NET THAT SURVIVES, and it is the one that matters.

    A claim the bounded repair cannot act on is withheld without buying a
    repair or recheck. The safety section it belonged to is
    emptied, and `may_deliver` REFUSES to let a patient see the plan until the
    doctor writes it. Staging job 7b339519 recorded "5 claim(s) were not
    supported by verification and were withheld" and then lost two phases and
    four exercises anyway; the delivery refusal is what replaced that hold.
    """
    def refuse_without_instruction(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "safety_alerts":
                # CONTRADICTED with no repair instruction: nothing the bounded
                # repair can act on, so it is withheld rather than rewritten.
                row.update(verdict="CONTRADICTED", repairable=False, repair_instruction="")
        return value

    provider = SchemaDrivenProvider(
        hooks={
            **hooks,
            "verify_complete_artifact": refuse_without_instruction,
            "repair_rejected_artifact_paths": _echo_replace,
        }
    )
    outcome = _run(provider)
    assert "safety_alerts" in outcome.withheld_paths
    assert outcome.artifact is not None
    assert outcome.artifact["plan"]["safety_alerts"] == []
    assert any(
        f.get("kind") == "safety_section_awaiting_doctor" for f in outcome.findings
    ), outcome.findings
    from app.features.plan_generation.application.candidate_delivery import may_deliver

    decision = may_deliver(outcome.artifact, None)
    assert not decision.permitted
    assert any("safety_alerts" in reason for reason in decision.reasons), decision.reasons


# ── the recheck after a repair, and a server leaf's provenance ──


def test_a_server_leaf_is_not_failed_for_citation_scope(hooks):
    """'Add provenance for fact-24 and fact-25' about a leaf the server made is
    not an objection to its content; the leaf is SUPPORTED with those ids and
    no repair is bought for it."""

    def cite_scope(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "reassessment":
                row.update(verdict="UNSUPPORTED", repairable=True,
                           reason_codes=["PROVENANCE_INCOMPLETE", "PROVENANCE_SCOPE_FACT-14_NOT_CITED"],
                           repair_instruction="Add fact-14 as provenance for the rivaroxaban statement.")
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": cite_scope})
    outcome = _run(provider)
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.repair_used is False
    assert outcome.physical_calls == 3
    row = next(r for r in outcome.artifact["verdicts"] if r["claim_path"] == "reassessment")
    assert row["verdict"] == "SUPPORTED"
    assert "SERVER_LEAF_PROVENANCE_IS_SERVER_OWNED" in row["reason_codes"]


# ── after the repair: one round, and what changed is disclosed ──


def test_the_bounded_repair_is_independently_rechecked_inside_logical_verification(hooks):
    """The repair cannot certify its own changes; one independent recheck follows."""
    rounds = {"n": 0}

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        rounds["n"] += 1
        for row in value["verdicts"]:
            if rounds["n"] == 1 and row["claim_path"] == "safety_alerts":
                row.update(
                    verdict="CONTRADICTED",
                    repairable=True,
                    repair_instruction="Change the criterion.",
                )
        return value

    provider = SchemaDrivenProvider(
        hooks={
            **hooks,
            "verify_complete_artifact": verify,
            "repair_rejected_artifact_paths": _echo_replace,
        }
    )
    outcome = _run(provider)
    assert outcome.disposition == "PROCEED", outcome.findings
    assert rounds["n"] == 2, "the changed artifact needs one independent recheck"
    assert outcome.repair_used is True
    # Assess + author + verify + one repair + one recheck, three logical stages.
    assert outcome.physical_calls == 5, [c.operation for c in outcome.calls]
    assert len(outcome.logical_stages) == 3
    assert "safety_alerts" in outcome.repaired_paths


def test_a_repair_rejected_by_the_recheck_is_withheld_and_disclosed(hooks):
    """Doctor disclosure never turns an independently rejected correction into support."""
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "safety_alerts":
                row.update(
                    verdict="CONTRADICTED",
                    repairable=True,
                    repair_instruction="Change the criterion.",
                )
        return value

    provider = SchemaDrivenProvider(
        hooks={
            **hooks,
            "verify_complete_artifact": verify,
            "repair_rejected_artifact_paths": _echo_replace,
        }
    )
    outcome = _run(provider)
    assert outcome.disposition == "PROCEED", outcome.findings
    assert "safety_alerts" not in outcome.repaired_paths
    assert "safety_alerts" in outcome.withheld_paths
    assert outcome.artifact["plan"]["safety_alerts"] == []
    disclosure = next(
        f for f in outcome.findings if f.get("kind") == "unverified_claims_withheld"
    )
    assert "safety_alerts" in disclosure["paths"]
    assert {
        "kind": "content_withheld", "path": "safety_alerts"
    } in outcome.availability_notices
    gate = next(g for g in outcome.gates if g["gate"] == "recheck")
    assert gate["decision"] == "unsupported_withheld" and gate["rechecked"] > 0
    from app.features.plan_generation.application.candidate_delivery import may_deliver
    assert not may_deliver(outcome.artifact, None).permitted


@pytest.mark.parametrize("prior_reservations", [2, 3])
def test_insufficient_remaining_budget_refuses_paid_repair_and_withholds_rejected_claim(
    hooks, tmp_path, monkeypatch, prior_reservations
):
    """One or zero requests left cannot fund repair plus independent recheck."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.features.plan_generation.application import call_ledger, spend_ledger
    from app.features.plan_generation.application.candidate_delivery import may_deliver
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from app.models.plan_generation_call import PlanGenerationCall

    engine = create_engine("sqlite:///" + str(tmp_path / "repair-budget.db"),
                           connect_args={"check_same_thread": False})
    PlanGenerationCall.__table__.create(engine)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr("app.db.database.SessionLocal", sessions)
    monkeypatch.setattr("app.features.plan_generation.infrastructure.job_repo.claim_is_current",
                        lambda db, **kwargs: True)
    with sessions() as db:
        for attempt in range(prior_reservations):
            db.add(PlanGenerationCall(job_id="bounded-repair", attempt_no=attempt + 1,
                stage="unattributed", outcome="timeout" if attempt else "pending"))
        db.commit()

    def reject(req, value):
        value = candidate_hooks.verify(req, value)
        row = next(row for row in value["verdicts"] if row["claim_path"] == "safety_alerts")
        row.update(verdict="CONTRADICTED", repairable=True,
                   repair_instruction="Reconcile this alert with the supplied case.")
        return value

    inner = SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": reject,
        "repair_rejected_artifact_paths": _echo_replace})
    provider = RecordingLLMProvider(inner, record_artifacts=False)
    token = call_ledger._CONTEXT.set(None)
    try:
        call_ledger.begin("bounded-repair", prior_reservations + 1,
                          prior_physical_calls=prior_reservations, physical_call_cap=6)
        spend_ledger.begin()
        outcome = _run(provider)
        assert len(inner.calls) == 3
        assert len(outcome.logical_stages) == 3
        assert not outcome.repair_used
        assert all(call.stage != "repair_rejected_artifact_paths" for call in inner.calls)
        repair_gate = next(gate for gate in outcome.gates if gate["gate"] == "repair")
        assert repair_gate["decision"] == "skipped"
        assert "both repair and independent recheck" in repair_gate["reason"]
        assert "safety_alerts" in outcome.withheld_paths
        assert outcome.artifact["plan"]["safety_alerts"] == []
        assert not may_deliver(outcome.artifact, None).permitted
        with sessions() as db:
            assert db.query(PlanGenerationCall).count() == prior_reservations + 3
    finally:
        call_ledger._CONTEXT.reset(token)
        engine.dispose()
