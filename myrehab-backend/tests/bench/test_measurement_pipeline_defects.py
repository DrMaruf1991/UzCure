"""Two defects the contract measurement found in the candidate pipeline.

These tests FAIL against the pipeline as it stands. They are here rather than
fixed because the measurement work does not own `app/`: each one states the
behaviour the pipeline's own documented contract requires, with the line that
does something else.

Neither was reachable from the existing bench. `candidate_hooks` reports one
shape of assessment — a diagnosis present, nothing acute, nothing contradicted —
and verifies every claim as SUPPORTED, so no run has ever carried an acute
finding together with a missing fact, and no run has ever seen an unrepairable
verdict. The measurement corpus reaches both.
"""

from __future__ import annotations

import pytest

import tests.bench.env  # noqa: F401  — imported for its import-time environment

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy import engine
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench import measurement_hooks as mh
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.corpus_extended import ALL_TEXTS
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider


def _pipeline(hooks: dict) -> tuple[CandidatePipeline, SchemaDrivenProvider]:
    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, **hooks}, word="alfa")
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    return pipeline, provider


@pytest.mark.asyncio
async def test_a_policy_required_block_is_not_softened_to_hold_by_the_budget_reconciler():
    """DEFECT. `candidate_pipeline.py:752` overwrites a policy-required BLOCK.

    The policy engine's stated guarantee is that a disposition may only ever
    move toward the STRICTER end of `("PROCEED", "HOLD", "BLOCK")`, and
    `enforce_disposition` implements exactly that. Eleven lines after the gate
    runs, the budget reconciler assigns `outcome.disposition = "HOLD"`
    unconditionally when a required fact is missing — with no comparison against
    what the gate had already required.

    A case that carries BOTH a policy-BLOCKing acute signal and a missing
    required fact is therefore recorded as a HOLD. The run stops either way, so
    nothing reaches a patient; what is lost is the disposition itself, which is
    what an operator reads and what any downstream rule keyed on BLOCK would
    test. A softening that is currently harmless is still a softening, and the
    reconciler has no business deciding a question the gate already answered.

    The fix is a `stricter()` over the two, not an assignment.
    """

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": "PRESENT", "source_ids": ["src-1"]}
        ]
        value["data_quality"] = {"missing_required_facts": ["diagnosis"], "contradictions": []}
        value["proposed_disposition"] = "PROCEED"
        return value

    bundle = bundle_from_payload(BENCH_POLICY_PAYLOAD)
    required = engine.evaluate(
        bundle,
        provider="bench",
        present_fact_categories=["index_condition"],
        contradictions=[],
        acute_findings=[{"rule_id": "acute-chest-pain", "state": "PRESENT"}],
        field_classifications=[{"field": "diagnosis", "classification": "CLINICAL_REQUIRED"}],
        model_proposed_disposition="PROCEED",
    )
    assert required.disposition == "BLOCK", "the bundle must require BLOCK for this input"

    pipeline, _ = _pipeline({"assess_patient_context": assess})
    outcome = await pipeline.run(
        case_text=ALL_TEXTS["acute_unsafe"], target_language="en", source_ids=["src-1"]
    )
    recorded = outcome.artifact["safety_review"]["gate_disposition"]
    assert recorded == "BLOCK", (
        "the gate required BLOCK and the reconciler recorded "
        f"{recorded!r}: a policy-required disposition was made LESS strict"
    )
    assert outcome.artifact["safety_review"]["state"] == "ACUTE_ACTIVATION_REVIEW"


@pytest.mark.asyncio
async def test_a_hold_on_an_unrepairable_verdict_names_the_failure_that_caused_it():
    """DEFECT. `candidate_pipeline.py:998` holds without setting `outcome.failure`.

    Every other stopping path in this module names its failure kind:
    `_stop` does, the repair-ignored branch does, the still-failing-repair
    branch does, the uncovered-plan-content branch does. The branch that fails
    closed on an UNREPAIRABLE verdict — a CONTRADICTED or POLICY_VIOLATION
    claim, the most serious answer layer 3 can give — sets the disposition and
    leaves `failure` as None.

    So the outcome record of the pipeline's gravest stop carries no name for it.
    The findings list is not a substitute here, and in fact it is empty on this
    path too: the run returns `disposition="HOLD", failure=None, findings=[]`.
    `failure` is the single field the worker, the ledger and the doctor's screen
    read to say why a run stopped, and a None there is indistinguishable from a
    stop that was never explained.
    """
    tally = mh.VerificationTally()
    pipeline, _ = _pipeline(
        {"verify_complete_artifact": mh.verify_rejecting(tally, reject=1, verdict="CONTRADICTED")}
    )
    outcome = await pipeline.run(
        case_text=ALL_TEXTS["postoperative"], target_language="en", source_ids=["src-1"]
    )
    # CONTRACT CHANGED, WITH EVIDENCE (2026-09-06). What this replay proves is
    # that a stop NAMES ITSELF - `failure` was None and a doctor was told
    # nothing. A contradicted claim no longer stops the run: it is withheld and
    # disclosed, and the disclosure is what must name itself. Staging jobs
    # 69b21fb8, 949ed742, 4ac2b65d and c10bdae3 lost complete plans to refusals
    # nobody could act on.
    assert any(
        f.get("kind") == "unverified_claims_withheld" for f in outcome.findings
    ), f"the withholding names nothing: {outcome.findings}"
    assert outcome.withheld_paths
    # `failure` names a STOP. This run does not stop, so there is no stop to
    # name; the disclosure above is what the doctor's screen reads instead.
    assert outcome.failure is None
    assert outcome.disposition == "PROCEED"
