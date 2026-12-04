"""The repair gate never holds a plan on bookkeeping, and never buys a repair.

Staging job d997a4cd (build 42928ad, 2026-09-06): eleven rejected claims, ten
of them repairable; one CONTRADICTED verdict carried an exact repair
instruction, and two rejected author sentences sat beneath the `safety_alerts`
leaf. The gate cancelled the repair for both reasons and the routine case was
held. Under the three-call contract (owner, 2026-10-09) no repair is bought at
all: every rejected claim is withheld for the doctor and disclosed, the run
proceeds on the verified rest, and a withheld required section refuses delivery
until the doctor writes it. `needs_repair` still CLASSIFIES what the verifier
called repairable; the gate records that classification and the contract's
reason. Offline bench: no provider, PubMed or database call is made.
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
from tests.fixture_schema import create_tables

CONTRACT_REASON = "Exactly three paid calls: rejected claims are withheld for the doctor, never repaired."
THREE = ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]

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


def test_a_rejected_sentence_beneath_a_leaf_is_withheld_with_its_leaf_and_the_run_proceeds(hooks):
    """Was: ... does not cancel the repair. The leaf is withheld on its own
    verdict, the sentence beneath it is folded and withheld, nothing is bought
    after VERIFY, and the run proceeds on the verified rest."""
    seen = {"rounds": 0}

    def reject(req, value):
        value = candidate_hooks.verify(req, value)
        seen["rounds"] += 1
        rows = value["verdicts"]
        leaf = next((r for r in rows if r["claim_path"] == "safety_alerts"), None)
        assert leaf is not None, "the server asks about the required section as a leaf"
        leaf.update(verdict="CONTRADICTED", repairable=True,
                    repair_instruction="Change the alert to stop for pain that increases during exercise.")
        # An author sentence filed BENEATH a leaf, rejected on provenance.
        sentence = dict(rows[0])
        sentence.update(claim_path="phases.0.exercises.0.instructions", verdict="UNSUPPORTED", repairable=True,
                        reason_codes=["PROVENANCE_INCOMPLETE"], source_ids=[],
                        repair_instruction="Add fact-32 to the claim provenance.")
        rows.append(sentence)
        seen["child"] = "phases.0.exercises.0.instructions"
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": reject})
    steps: list[str] = []
    outcome = _run(provider, steps)
    assert [c.stage for c in provider.calls] == THREE
    assert [step for step in steps if step in set(THREE) | {
        "repair_rejected_artifact_paths", "recheck_repaired_artifact_paths"}] == THREE
    assert seen["rounds"] == 1
    assert outcome.repair_used is False and outcome.repaired_paths == []
    assert "safety_alerts" in outcome.withheld_paths
    assert seen["child"] in outcome.withheld_paths, "the sentence is withheld, not repaired"
    gate = next(g for g in outcome.gates if g["gate"] == "repair")
    assert (gate["decision"], gate["reason"]) == ("skipped", CONTRACT_REASON)
    assert seen["child"] in gate["folded_sentences"]
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.artifact is not None
    assert outcome.logical_stages[-1] == "verify_complete_artifact"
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


# ── a VERIFY rejection: one round, withheld and disclosed ──


def test_a_verifier_rejection_is_never_rechecked_or_repaired(hooks):
    """Was: the bounded repair is independently rechecked inside logical
    verification. Nothing changes the artifact after VERIFY, so there is no
    second round: the rejected leaf is withheld, in exactly three calls."""
    rounds = {"n": 0}

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        rounds["n"] += 1
        for row in value["verdicts"]:
            if row["claim_path"] == "safety_alerts":
                row.update(verdict="CONTRADICTED", repairable=True, repair_instruction="Change the criterion.")
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": verify})
    outcome = _run(provider)
    assert outcome.disposition == "PROCEED", outcome.findings
    assert rounds["n"] == 1
    assert outcome.repair_used is False
    assert outcome.physical_calls == 3, [c.operation for c in outcome.calls]
    assert len(outcome.logical_stages) == 3
    assert "safety_alerts" in outcome.withheld_paths and "safety_alerts" not in outcome.repaired_paths


def test_a_rejected_safety_leaf_is_withheld_and_disclosed(hooks):
    """Was: a repair rejected by the recheck is withheld and disclosed. The
    doctor's disclosure never turns a VERIFY rejection into support: the leaf is
    withheld, named in the finding and the availability notice, the repair gate
    gives the contract's reason, and delivery waits for the doctor."""
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "safety_alerts":
                row.update(verdict="CONTRADICTED", repairable=True, repair_instruction="Change the criterion.")
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": verify})
    outcome = _run(provider)
    assert outcome.disposition == "PROCEED", outcome.findings
    assert "safety_alerts" not in outcome.repaired_paths
    assert "safety_alerts" in outcome.withheld_paths
    assert outcome.artifact["plan"]["safety_alerts"] == []
    disclosure = next(f for f in outcome.findings if f.get("kind") == "unverified_claims_withheld")
    assert "safety_alerts" in disclosure["paths"]
    assert {"kind": "content_withheld", "path": "safety_alerts"} in outcome.availability_notices
    gate = next(g for g in outcome.gates if g["gate"] == "repair")
    assert (gate["decision"], gate["reason"]) == ("skipped", CONTRACT_REASON)
    assert "safety_alerts" in gate["repairable"], "the verifier's classification is still recorded"
    assert not any(g["gate"] == "recheck" for g in outcome.gates)
    from app.features.plan_generation.application.candidate_delivery import may_deliver
    assert not may_deliver(outcome.artifact, None).permitted


def test_a_repairable_rejection_buys_nothing_through_the_real_recorder(hooks, tmp_path, monkeypatch):
    """Was: insufficient remaining budget refuses a paid repair and withholds the
    rejected claim. Whatever the budget, the recorder writes exactly the three
    calls: the rejected claim is withheld with the contract's reason."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.features.plan_generation.application import call_ledger, spend_ledger
    from app.features.plan_generation.application.candidate_delivery import may_deliver
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from app.models.plan_generation_call import PlanGenerationCall

    engine = create_engine("sqlite:///" + str(tmp_path / "repair-budget.db"),
                           connect_args={"check_same_thread": False})
    create_tables(engine, PlanGenerationCall)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr("app.db.database.SessionLocal", sessions)
    monkeypatch.setattr("app.features.plan_generation.infrastructure.job_repo.claim_is_current",
                        lambda db, **kwargs: True)

    def reject(req, value):
        value = candidate_hooks.verify(req, value)
        row = next(row for row in value["verdicts"] if row["claim_path"] == "safety_alerts")
        row.update(verdict="CONTRADICTED", repairable=True,
                   repair_instruction="Reconcile this alert with the supplied case.")
        return value

    inner = SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": reject})
    provider = RecordingLLMProvider(inner, record_artifacts=False)
    token = call_ledger._CONTEXT.set(None)
    try:
        call_ledger.begin("bounded-repair", 1, physical_call_cap=5)
        spend_ledger.begin()
        outcome = _run(provider)
        assert [call.stage for call in inner.calls] == THREE
        assert len(outcome.logical_stages) == 3
        assert not outcome.repair_used
        repair_gate = next(gate for gate in outcome.gates if gate["gate"] == "repair")
        assert (repair_gate["decision"], repair_gate["reason"]) == ("skipped", CONTRACT_REASON)
        assert "safety_alerts" in outcome.withheld_paths
        assert outcome.artifact["plan"]["safety_alerts"] == []
        assert not may_deliver(outcome.artifact, None).permitted
        with sessions() as db:
            assert [row.stage for row in db.query(PlanGenerationCall).order_by(PlanGenerationCall.id)] == THREE
    finally:
        call_ledger._CONTEXT.reset(token)
        engine.dispose()
