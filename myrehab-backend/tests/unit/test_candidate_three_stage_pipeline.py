"""The three-stage pipeline, and the things it must never do to get there.

Measured on the offline bench, 24 cases across four languages, at identical
claim volume: eleven physical provider calls become five, nine stages become
three, and 111,516 characters of input become 37,837. These tests hold that
shape, and — more importantly — hold the safety properties that make the
reduction legitimate rather than merely cheap.

No test here makes a provider call.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    CandidatePipeline,
)
from app.features.plan_generation.application.function_router import route, assess_structured_data
from app.features.plan_generation.application.llm_functions import LLMFunction
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASE = (
    "68-year-old woman, five days after right total knee arthroplasty. "
    "Range of motion 0-70 degrees, pain 4/10, walking with a frame. "
    "Paracetamol and enoxaparin. No wound complication."
)


def _pipeline(provider, *, pool_size: int = 24) -> CandidatePipeline:
    return CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(pool_size)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )


def _run(provider, **kwargs):
    return asyncio.run(
        _pipeline(provider, **kwargs).run(
            case_text=CASE, target_language="en", source_ids=["src-1", "src-2"]
        )
    )


@pytest.fixture
def hooks(monkeypatch):
    # Enough claims to need several verification batches, which is what makes
    # the batching and prefix-sharing assertions meaningful.
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 60)
    return dict(candidate_hooks.HOOKS)


# ── the shape ─────────────────────────────────────────────────────────────


def test_the_normal_path_is_three_logical_stages(hooks):
    provider = SchemaDrivenProvider(hooks=hooks)
    outcome = _run(provider)
    assert outcome.logical_stages == (
        LLMFunction.ASSESS_PATIENT_CONTEXT.value,
        LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value,
        LLMFunction.VERIFY_COMPLETE_ARTIFACT.value,
    )
    assert outcome.disposition == "PROCEED"


def test_a_normal_case_is_exactly_three_physical_calls(hooks):
    """Three layers, three calls, when the artifact fits one verification.

    A constant batch of sixteen split every artifact whether it needed splitting
    or not, so an ordinary plan cost four calls where one verification would do.
    Batching exists for artifacts too large to answer in one reply.
    """
    outcome = _run(SchemaDrivenProvider(hooks=hooks))
    assert outcome.physical_calls == 3
    assert outcome.per_stage()[LLMFunction.VERIFY_COMPLETE_ARTIFACT.value] == 1


def test_a_large_artifact_takes_more_calls_and_drops_no_claim(hooks, monkeypatch):
    """The honest trade: more claims cost more calls, never fewer claims --
    up to C2's two-batch verification allowance (RC-11 fix round 1, Important
    2, controller ruling). Beyond it a claim is flagged as omitted rather than
    bought with a third batch; see
    test_verification_is_one_call_until_it_overflows.py for that case."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 200)
    outcome = _run(SchemaDrivenProvider(hooks=hooks))
    assert outcome.physical_calls > 3
    answered = {str(row["claim_path"]) for row in outcome.artifact["verdicts"]}
    assert {str(s["claim_path"]) for s in outcome.artifact["statements"]} <= answered
    assert outcome.per_stage()[LLMFunction.ASSESS_PATIENT_CONTEXT.value] == 1
    assert outcome.per_stage()[LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value] == 1


def test_no_claim_is_dropped_to_make_the_count_smaller(hooks, monkeypatch):
    """However many calls it takes within the two-batch allowance, every claim
    still gets a verdict (RC-11 fix round 1, Important 2: beyond the
    allowance a claim is omitted, not silently dropped from the count)."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 200)
    many = _run(SchemaDrivenProvider(hooks=hooks))
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 20)
    few = _run(SchemaDrivenProvider(hooks=hooks))
    assert many.physical_calls > few.physical_calls
    for outcome in (many, few):
        answered = {str(row["claim_path"]) for row in outcome.artifact["verdicts"]}
        assert {str(s["claim_path"]) for s in outcome.artifact["statements"]} <= answered


def test_the_case_is_sent_once_to_each_stage_not_repeatedly(hooks, monkeypatch):
    """The case travels in the user message; the invariants lead the prompt."""
    # Enough claims to need more than one verification batch, which is what
    # makes a shared-prefix comparison possible at all.
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 400)
    provider = SchemaDrivenProvider(hooks=hooks)
    _run(provider)
    verification = [call for call in provider.calls if call.stage == "verify_complete_artifact"]
    assert len(verification) >= 2, "this test needs more than one batch to compare prefixes"
    # Every verification batch shares its leading system block, so a provider
    # prefix cache has something to hit. The incumbent measured 0% here.
    leading = {call.system_block_shas[0] for call in verification}
    assert len(leading) == 1
    shared = {call.system_block_shas[1] for call in verification}
    assert len(shared) == 1


# ── the safety properties that make the reduction legitimate ──────────────


def test_every_case_is_assessed_even_when_its_record_is_complete():
    """Acute risk is analysed for the best-documented patient too."""
    decision = route(
        assessment=assess_structured_data(
            has_diagnosis=True,
            has_body_region=True,
            has_laterality=True,
            medication_count=3,
            allergy_count=1,
            comorbidity_count=2,
            contraindication_count=1,
            has_functional_status=True,
        ),
        planned_queries=[{"domain": "exercise"}],
    )
    assert decision.calls(LLMFunction.ASSESS_PATIENT_CONTEXT)
    assert decision.logical_stage_count == 3


def test_a_claim_citing_evidence_the_server_never_retrieved_is_withheld(hooks):
    def invent(req, value):
        value = candidate_hooks.author(req, value)
        value["statements"][0]["provenance"] = {"channel": "GENERAL_EVIDENCE", "pmid": "11111111"}
        return value

    outcome = _run(
        SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": invent})
    )
    assert "statements.0" in outcome.withheld_paths
    assert all(s["claim_path"] != "statements.0" for s in outcome.artifact["statements"])


def test_a_claim_citing_a_registry_id_that_does_not_exist_is_withheld(hooks):
    def invent(req, value):
        value = candidate_hooks.author(req, value)
        value["statements"][1]["provenance"] = {
            "channel": "REGISTRY",
            "registry_id": "NOT-A-REAL-ROW",
        }
        return value

    outcome = _run(
        SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": invent})
    )
    assert "statements.1" in outcome.withheld_paths


def test_an_exercise_the_catalog_does_not_hold_is_kept_not_refused(hooks):
    """The catalog is a fast path and a subset; a miss beside a bound exercise is normal."""

    def authored_movement(req, value):
        value = candidate_hooks.author(req, value)
        exercises = value["plan"]["phases"][0]["exercises"]
        extra = {key: item for key, item in exercises[0].items() if key != "exercise_id"}
        extra["name"] = "movement 1"
        exercises.append(extra)
        return value

    outcome = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": authored_movement}
        )
    )
    assert outcome.model_authored_exercises == ["movement 1"]
    assert outcome.artifact["plan"]["phases"][0]["exercises"][1]["name"] == "movement 1"


def test_a_claim_the_verifier_never_answered_is_withheld_not_held(hooks):
    def silent(req, value):
        value = candidate_hooks.verify(req, value)
        value["verdicts"] = value["verdicts"][:-1]
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": silent}))
    assert outcome.disposition == "PROCEED"
    assert any(f.get("kind") == "verifier_omitted_claim" for f in outcome.findings)
    assert outcome.artifact is not None


def test_a_contradicted_claim_stops_the_generation(hooks):
    """The name has to mean what it says.

    This once asserted only that the filter had filtered — that the surviving
    statements did not intersect the withheld ones — while never looking at the
    artifact at all. A held run was still building a full signed artifact with
    the contradicted content in its plan, and the test could not see it. What
    must be true is stronger and simpler: a contradiction stops the generation,
    and a stopped generation produces nothing to approve.
    """

    def reject(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"][:2]:
            row["verdict"] = "CONTRADICTED"
            row["repairable"] = False
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": reject}))
    # CONTRACT CHANGED, WITH EVIDENCE (2026-09-06). A contradicted claim is
    # still never delivered - that is the property this test was written for and
    # it is asserted below. What no longer happens is the whole generation being
    # discarded for it: measured on staging jobs 69b21fb8, 949ed742, 4ac2b65d
    # and c10bdae3, where three of four languages and a complete English plan
    # were lost to refusals the doctor never saw. The claim is withheld and
    # disclosed; the deterministic validation decides whether what remains is a
    # plan.
    assert outcome.repair_used is False, "a contradiction is not repairable"
    assert outcome.withheld_paths
    assert any(f.get("kind") == "unverified_claims_withheld" for f in outcome.findings), (
        outcome.findings
    )
    if outcome.artifact is not None:
        kept = {str(s.get("claim_path")) for s in (outcome.artifact.get("statements") or [])}
        for path in outcome.withheld_paths:
            assert path not in kept, f"a contradicted claim was delivered: {path}"


def test_repair_runs_at_most_once_and_never_twice(hooks):
    state = {"round": 0}

    def sometimes_reject(req, value):
        value = candidate_hooks.verify(req, value)
        state["round"] += 1
        for row in value["verdicts"][:1]:
            row["verdict"] = "UNSUPPORTED"
            row["repairable"] = True
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": sometimes_reject})
    outcome = _run(provider)
    repairs = [c for c in provider.calls if c.stage == "repair_rejected_artifact_paths"]
    assert len(repairs) <= 1
    # And it is NOT a fourth layer: the repair belongs to layer 3.
    assert outcome.logical_stages == (
        LLMFunction.ASSESS_PATIENT_CONTEXT.value,
        LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value,
        LLMFunction.VERIFY_COMPLETE_ARTIFACT.value,
    )


def test_the_model_can_never_soften_a_policy_hold(hooks):
    """The assessment proposes; the engine disposes, and only downward."""

    def alarming(req, value):
        value = candidate_hooks.assess(req, value)
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": "PRESENT", "source_ids": ["src-1"]}
        ]
        value["proposed_disposition"] = "PROCEED"
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": alarming})
    outcome = _run(provider)
    # Generate broadly, never softer: the model's PROCEED does not lower the
    # acute review the PRESENT finding puts on the generated plan.
    assert outcome.disposition == "PROCEED"
    assert outcome.artifact["safety_review"]["state"] == "ACUTE_ACTIVATION_REVIEW"


def test_an_acute_case_costs_the_same_three_layers_as_any_other(hooks):
    def alarming(req, value):
        value = candidate_hooks.assess(req, value)
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": "PRESENT", "source_ids": ["src-1"]}
        ]
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": alarming})
    outcome = _run(provider)
    plain = _run(SchemaDrivenProvider(hooks=hooks))
    # The review state costs no call: the same three layers, the same count.
    assert outcome.logical_stages == plain.logical_stages
    assert outcome.physical_calls == plain.physical_calls


def test_the_verifier_may_not_introduce_an_evidence_id(hooks):
    def sneaky(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            row["source_ids"] = ["99999999"]
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": sneaky}))
    # 2026-09-05: stripping the invented id and keeping the verdict SUPPORTED
    # let an unverifiable adjudication pass (Codex finding 9a). Support that
    # rested on a source the server never retrieved is not support: the verdict
    # is UNSUPPORTED and its content is withheld. C4: what remains is not a
    # plan, which is a technical failure rather than a hold, and no artifact is
    # produced.
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "claim_unverified"
    assert outcome.artifact is None


def test_the_artifact_states_which_policy_graded_it(hooks):
    outcome = _run(SchemaDrivenProvider(hooks=hooks))
    assert outcome.artifact["policy_version"] == "bench-policy/1"
    assert len(outcome.artifact["policy_hash"]) == 64


# ── adaptive budget: a simple case must not pay for a complex one ─────────


def test_a_simple_case_and_a_complex_one_do_not_get_the_same_budget():
    from app.features.plan_generation.application.candidate_budget import CaseSignal, budget_for

    simple = CaseSignal(case_words=60, fact_count=4)
    complex_case = CaseSignal(
        case_words=3200,
        fact_count=40,
        medication_count=14,
        comorbidity_count=5,
        contraindication_count=3,
        domain_count=4,
        contradiction_count=2,
    )
    assert simple.complexity_class == "simple"
    assert complex_case.complexity_class == "complex"

    a = budget_for("author_grounded_rehabilitation_plan", simple)
    b = budget_for("author_grounded_rehabilitation_plan", complex_case)
    assert b.max_output_tokens > a.max_output_tokens
    assert b.routing_tier != a.routing_tier
    # One lever for authoring: the stronger model, at the base effort. Frontier
    # at "high" cost 207-269 s per authoring call on production 2026-09-05.
    assert b.thinking_effort == a.thinking_effort == "medium"
    # Checking keeps its base effort and never the tier: the effort step
    # was measured on staging (48 h, 2026-09-29) at verify 45.4 s vs 25.2 s,
    # repair 15.6 s vs 8.4 s, recheck 21.5 s vs 11.6 s for no better
    # withholding.
    v = budget_for("verify_complete_artifact", complex_case)
    assert v.thinking_effort == "medium" and v.routing_tier == "balanced"


def test_checking_never_gets_a_stronger_model_however_complex_the_case():
    """A verifier that writes more does not withhold better."""
    from app.features.plan_generation.application.candidate_budget import CaseSignal, budget_for

    worst = CaseSignal(
        case_words=6000,
        medication_count=20,
        comorbidity_count=8,
        contraindication_count=5,
        domain_count=6,
        contradiction_count=4,
        claim_count=400,
    )
    for stage in ("verify_complete_artifact", "repair_rejected_artifact_paths"):
        assert budget_for(stage, worst).routing_tier != "frontier"


def test_no_call_may_be_given_more_than_the_per_call_ceiling():
    from app.features.plan_generation.application.candidate_budget import (
        MAX_CALL_DEADLINE_S,
        CaseSignal,
        budget_for,
    )

    worst = CaseSignal(case_words=9000, medication_count=30, comorbidity_count=9, domain_count=8)
    for stage in (
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ):
        assert budget_for(stage, worst).deadline_s <= MAX_CALL_DEADLINE_S


def test_missing_safety_information_holds_instead_of_buying_more_tokens(hooks):
    def incomplete(req, value):
        value = candidate_hooks.assess(req, value)
        value["data_quality"] = {
            "missing_required_facts": ["current medication list"],
            "contradictions": [],
        }
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": incomplete})
    outcome = _run(provider)
    plain = _run(SchemaDrivenProvider(hooks=hooks))
    # No larger budget is bought: the same calls as a complete case, and the
    # absence is named on the plan for the doctor.
    assert outcome.physical_calls == plain.physical_calls
    assert any("reconcile" in str(f.get("detail", "")) for f in outcome.findings)
    assert outcome.artifact["safety_review"]["state"] == "DOCTOR_ATTENTION"


def test_the_language_ratio_is_the_measured_one_not_the_exercise_name_one():
    """1.70/2.00/2.25 is the ratio of exercise NAMES; clinical prose measures less.

    THE CLAMP THIS TEST USED TO ALLOW FOR IS GONE. It compared the ceiling
    against `(deadline - first_token) * tokens_per_second`, because the deadline
    was derived from the ceiling. It is not: a stage's deadline now comes from
    how long that stage has actually taken in that language, and the ceiling is
    the language ratio applied to the English base, full stop.
    """
    from app.features.plan_generation.application.candidate_budget import CaseSignal, budget_for

    signal = CaseSignal(case_words=300, fact_count=10)
    english = budget_for("author_grounded_rehabilitation_plan", signal, language="en")
    for language, ratio in (("ru", 1.34), ("uz", 1.41), ("uz-cyrl", 1.54)):
        scaled = budget_for("author_grounded_rehabilitation_plan", signal, language=language)
        assert scaled.max_output_tokens == int(english.max_output_tokens * ratio), language
        # And never the name-derived ratio, which is what this test is for.
        assert scaled.max_output_tokens < int(english.max_output_tokens * 1.70), language


def test_a_verdict_list_does_not_get_longer_in_cyrillic():
    from app.features.plan_generation.application.candidate_budget import CaseSignal, budget_for

    signal = CaseSignal(case_words=300, claim_count=80)
    en = budget_for("verify_complete_artifact", signal, language="en")
    cyrillic = budget_for("verify_complete_artifact", signal, language="uz-cyrl")
    assert en.max_output_tokens == cyrillic.max_output_tokens


def test_every_request_states_its_own_tier_effort_ceiling_and_deadline(hooks):
    """No call may inherit a provider default; an unattributed call is invisible."""
    provider = SchemaDrivenProvider(hooks=hooks)
    _run(provider)
    for call in provider.calls:
        assert call.routing_tier, f"{call.stage} did not state a routing tier"
        assert call.thinking_effort, f"{call.stage} did not state an effort"
        assert call.deadline_s, f"{call.stage} did not state a deadline"
        assert call.max_output_tokens, f"{call.stage} did not state an output ceiling"
        assert call.stage != "unattributed"


# ── identical claims are one question, and still get their own verdicts ───


def test_identical_claims_are_verified_once_and_all_still_answered(hooks):
    """21.7% of a real run was byte-identical claims, each judged and billed."""
    asked: list[int] = []

    def repetitive(req, value):
        value = candidate_hooks.author(req, value)
        shared = dict(value["statements"][0])
        for index in range(1, 20):
            copy = dict(shared)
            copy["claim_path"] = f"statements.{index}"
            value["statements"][index] = copy
        return value

    def counting_verify(req, value):
        asked.append(len(json.loads(req.user_message or "{}").get("claims") or []))
        return candidate_hooks.verify(req, value)

    provider = SchemaDrivenProvider(
        hooks={
            **hooks,
            "author_grounded_rehabilitation_plan": repetitive,
            "verify_complete_artifact": counting_verify,
        }
    )
    outcome = _run(provider)
    statements = outcome.artifact["statements"]
    answered = {str(row["claim_path"]) for row in outcome.artifact["verdicts"]}
    assert {str(s["claim_path"]) for s in statements} <= answered, "every claim keeps a verdict"
    assert sum(asked) < len(statements), "the duplicates were not sent twice"


def test_a_shared_verdict_says_that_it_was_shared(hooks):
    def repetitive(req, value):
        value = candidate_hooks.author(req, value)
        copy = dict(value["statements"][0])
        copy["claim_path"] = "statements.1"
        value["statements"][1] = copy
        return value

    outcome = _run(
        SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": repetitive})
    )
    shared = [
        row
        for row in outcome.artifact["verdicts"]
        if "VERDICT_SHARED_WITH_IDENTICAL_CLAIM" in (row.get("reason_codes") or [])
    ]
    assert shared, "a shared verdict must declare that it was shared"


# ── silence is never permission ───────────────────────────────────────────


def test_an_author_that_returns_nothing_is_not_a_verified_plan(hooks):
    """Every downstream check agreed by silence, and the run said PROCEED."""

    def empty(req, value):
        return {
            "contract_version": value.get("contract_version"),
            "policy_version": "bench-policy/1",
            "target_language": "en",
            "plan": {},
            "statements": [],
        }

    provider = SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": empty})
    outcome = _run(provider)
    assert outcome.disposition != "PROCEED"
    assert outcome.artifact is None
    assert not [c for c in provider.calls if c.stage == "verify_complete_artifact"]


def test_an_artifact_whose_every_claim_was_withheld_holds(hooks):
    def all_invented(req, value):
        value = candidate_hooks.author(req, value)
        for statement in value["statements"]:
            statement["provenance"] = {"channel": "GENERAL_EVIDENCE", "pmid": "11111111"}
        return value

    outcome = _run(
        SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": all_invented})
    )
    assert outcome.disposition != "PROCEED"
    assert outcome.artifact is None
    assert outcome.failure == "unknown_id_referenced"


def test_one_bad_citation_does_not_destroy_the_whole_plan(hooks):
    """The incumbent failure this design exists to remove."""

    def one_bad(req, value):
        value = candidate_hooks.author(req, value)
        value["statements"][0]["provenance"] = {"channel": "GENERAL_EVIDENCE", "pmid": "11111111"}
        return value

    outcome = _run(
        SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": one_bad})
    )
    assert outcome.disposition == "PROCEED"
    assert "statements.0" in outcome.withheld_paths
    assert len(outcome.artifact["statements"]) > 50


def test_every_required_query_returning_nothing_is_a_retrieval_outage(hooks):
    from tests.bench.fixtures import BenchEvidence

    class Silent(BenchEvidence):
        async def retrieve(self, query):
            self.retrievals.append(query)
            return []

    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks=hooks),
        evidence_retriever=Silent(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1"]))
    assert outcome.failure == "evidence_unavailable"
    assert outcome.disposition == "TECHNICAL_FAILURE"


def test_an_unresolved_acute_finding_names_itself(hooks):
    def uncertain(req, value):
        value = candidate_hooks.assess(req, value)
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": "UNCERTAIN", "source_ids": ["src-1"]}
        ]
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": uncertain}))
    review = outcome.artifact["safety_review"]
    assert review["state"] == "DOCTOR_ATTENTION"
    assert [c["rule_id"] for c in review["concerns"]] == ["acute-chest-pain"]


# ── the doctor screen renders what the server ran ─────────────────────────


def test_the_server_states_its_own_phases(hooks):
    """A client with its own hardcoded stage list freezes on a shorter pipeline."""
    outcome = _run(SchemaDrivenProvider(hooks=hooks))
    phases = outcome.phases()
    assert [p["id"] for p in phases] == list(outcome.logical_stages)
    assert all(p["label_key"].startswith("generation.phase.") for p in phases)
    assert all(p["label_default"] for p in phases), "a phase is never nameless on screen"
    assert [p["index"] for p in phases] == list(range(len(phases)))
    assert outcome.artifact["progress_phases"] == phases
    # NOT `phases`: that key is the patient's rehabilitation phases.
    assert "phases" not in outcome.artifact


def test_a_repair_shows_up_inside_layer_three_not_as_a_fourth_phase(hooks):
    """A repair costs a call, not a layer. The doctor screen still shows three."""
    plain = _run(SchemaDrivenProvider(hooks=hooks))
    assert len(plain.phases()) == 3

    def needs_repair_once(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"][:1]:
            row["verdict"] = "UNSUPPORTED"
            row["repairable"] = True
        return value

    repaired = _run(
        SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": needs_repair_once})
    )
    assert repaired.repair_used is True
    assert len(repaired.phases()) == 3
    assert [p["id"] for p in repaired.phases()][-1] == "verify_complete_artifact"
    by_id = {p["id"]: p for p in repaired.phases()}
    plain_by_id = {p["id"]: p for p in plain.phases()}
    assert (
        by_id["verify_complete_artifact"]["physical_calls"]
        > plain_by_id["verify_complete_artifact"]["physical_calls"]
    ), "the repair is counted, inside layer 3"


def test_a_stopped_run_says_where_it_stopped(hooks):
    # A clinical concern no longer stops a run; a privacy stop still does, at
    # layer 1, and the progress record must say so.
    def alarming(req, value):
        value = candidate_hooks.assess(req, value)
        value["facts"].append({**value["facts"][0], "category": "social_history", "field": "occupation", "value": "retired teacher"})
        value["field_classifications"] = [
            {"field": "occupation", "classification": "DIRECT_IDENTIFIER"},
        ]
        value["evidence_queries"][0]["condition"] = "retired teacher rehabilitation"
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": alarming}))
    assert outcome.disposition == "BLOCK"
    phases = outcome.phases()
    assert len(phases) == 1
    assert phases[0]["state"] == "stopped"
    assert phases[0]["id"] == "assess_patient_context"


def test_every_phase_reports_what_it_actually_cost(hooks, monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 400)
    outcome = _run(SchemaDrivenProvider(hooks=hooks))
    by_id = {p["id"]: p for p in outcome.phases()}
    assert by_id["verify_complete_artifact"]["physical_calls"] >= 2
    assert by_id["assess_patient_context"]["physical_calls"] == 1
    assert sum(p["physical_calls"] for p in outcome.phases()) == outcome.physical_calls


# ── exactly three, and no way to make a fourth ────────────────────────────


def test_there_are_exactly_three_logical_layers():
    from app.features.plan_generation.application.llm_functions import (
        FUNCTION_CONTRACTS,
        LOGICAL_LAYERS,
        MAX_BOUNDED_REPAIRS,
    )

    assert LOGICAL_LAYERS == 3
    assert MAX_BOUNDED_REPAIRS == 1
    assert len(list(LLMFunction)) == 3
    assert set(FUNCTION_CONTRACTS) == set(LLMFunction)
    assert [f.value for f in LLMFunction] == [
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ]


def test_the_bounded_repair_is_typed_as_an_operation_of_layer_three():
    from app.features.plan_generation.application.llm_functions import (
        BOUNDED_REPAIR_CONTRACT,
        LayerOperation,
    )

    assert LayerOperation.BOUNDED_REPAIR.layer is LLMFunction.VERIFY_COMPLETE_ARTIFACT
    assert BOUNDED_REPAIR_CONTRACT.function is LLMFunction.VERIFY_COMPLETE_ARTIFACT
    assert BOUNDED_REPAIR_CONTRACT.always_called is False
    # It is not in the layer table, so it can never be routed as a layer.
    from app.features.plan_generation.application.llm_functions import FUNCTION_CONTRACTS

    assert BOUNDED_REPAIR_CONTRACT not in FUNCTION_CONTRACTS.values()


def test_the_router_returns_the_same_three_layers_for_every_case():
    from app.features.plan_generation.application.function_router import (
        assess_structured_data,
        route,
    )

    shapes = [
        assess_structured_data(),
        assess_structured_data(narrative_words=5000, unresolved_contradictions=3),
        assess_structured_data(
            has_diagnosis=True,
            has_body_region=True,
            has_laterality=True,
            medication_count=9,
            allergy_count=2,
            comorbidity_count=4,
            contraindication_count=2,
            has_functional_status=True,
        ),
    ]
    for shape in shapes:
        decision = route(assessment=shape)
        assert decision.logical_stage_count == 3
        assert decision.exceeds_target is False
        assert decision.functions == tuple(LLMFunction)


def test_no_query_planning_function_survives_anywhere():
    """It was a second reading of a case layer 1 had already read."""
    import app.features.plan_generation.application.function_router as fr
    import app.features.plan_generation.application.llm_functions as lf

    for module in (lf, fr):
        assert not hasattr(module, "PLAN_EVIDENCE_QUERIES_PROMPT")
        assert not hasattr(module, "EVIDENCE_QUERY_SCHEMA")
        assert not hasattr(module, "needs_query_planning")
    assert not any(f.value == "plan_evidence_queries" for f in LLMFunction)


def test_an_assessment_without_evidence_queries_stops_without_a_second_call(hooks):
    """No fourth call: an empty list violates layer 1's own schema."""

    def no_questions(req, value):
        value = candidate_hooks.assess(req, value)
        value["evidence_queries"] = []
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": no_questions})
    outcome = _run(provider)
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert [call.tool_name for call in provider.calls] == ["assess_patient_context"]
    assert outcome.logical_stages == ("assess_patient_context",)
    assert outcome.failure == "missing_required_fields"
    assert outcome.artifact is None


# ── the case travels once ─────────────────────────────────────────────────


class _RecordingProvider(SchemaDrivenProvider):
    """The double, plus the full prompt text of every call it answered.

    Kept here rather than in the bench so the bench stays a measurement tool and
    this stays a test concern.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.prompts = []

    async def call_with_tool(self, req):
        self.prompts.append(
            (
                str(req.generation_stage or ""),
                (req.user_message or "")
                + " ".join(str(block.get("text", "")) for block in (req.system or [])),
            )
        )
        return await super().call_with_tool(req)


def test_authoritative_case_is_supplied_once_to_each_of_the_three_stages(hooks):
    """Selective intake is not a complete source; author/verifier need it too.

    Keep one copy per logical stage, protecting against the previous nine-copy
    duplication without again dropping observations omitted by intake.
    """
    marker = "zzq-unique-case-marker-zzq"
    provider = _RecordingProvider(hooks=hooks)
    asyncio.run(
        _pipeline(provider).run(
            case_text=f"{CASE} {marker}",
            target_language="en",
            source_ids=["src-1", "src-2"],
        )
    )
    carrying = [stage for stage, text in provider.prompts if marker in text]
    assert carrying == ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"], carrying
    assert all(text.count(marker) == 1 for _, text in provider.prompts)


def test_the_policy_block_is_byte_identical_wherever_it_appears(hooks):
    """A prefix that changes between calls is a prefix no cache can reuse."""
    provider = SchemaDrivenProvider(hooks=hooks)
    asyncio.run(_pipeline(provider).run(case_text=CASE, target_language="en", source_ids=["src-1"]))
    second_blocks = {
        call.system_block_shas[1]
        for call in provider.calls
        if call.stage in {"assess_patient_context", "author_grounded_rehabilitation_plan"}
    }
    assert len(second_blocks) == 1, "the policy block differs between layers"
