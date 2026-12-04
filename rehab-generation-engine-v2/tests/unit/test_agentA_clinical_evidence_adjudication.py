"""Agent A (clinical / evidence architecture) — machine-checkable adjudications.

These tests exist to DECIDE, not to guard: each one turns a claim in
`docs/audits/2026-09-03/AGENT-A-clinical-evidence.md` into an assertion that
either holds on this tree or fails loudly. They make no network call, mock no
provider, and import only pure modules.

Nothing here modifies application code.
"""
from __future__ import annotations

import inspect
from datetime import date

import pytest

from app.features.plan_generation.application import function_router as fr
from app.features.plan_generation.application import llm_functions as lf
from app.features.plan_generation.policy import bundle as pb
from app.features.plan_generation.policy import engine as pe


# ── ADJUDICATION (c): is a separate acute-safety LLM stage needed? ─────────
#
# The candidate says no: ASSESS carries acute risk (section D) and the policy
# engine enforces it. These four tests measure whether that actually holds.


def test_acute_risk_lives_only_in_the_assess_function() -> None:
    """Each strategy assesses acute risk once; the combined arm includes Assess."""
    carriers = [
        f.value
        for f, contract in lf.FUNCTION_CONTRACTS.items()
        if "ACUTE RISK" in contract.system_prompt
    ]
    from app.features.plan_generation.application.generation_strategy import STAGES_BY_STRATEGY
    assert set(carriers) == {
        lf.LLMFunction.ASSESS_PATIENT_CONTEXT.value,
        lf.LLMFunction.AUTHOR_COMPLETE_PLAN_SINGLE_REQUEST.value,
    }, carriers
    assert all(len(set(stages) & set(carriers)) == 1 for stages in STAGES_BY_STRATEGY.values())
    # And only ASSESS returns acute findings the engine can grade.
    assert "acute_findings" in lf.PATIENT_CONTEXT_ASSESSMENT_SCHEMA["required"]
    for f, contract in lf.FUNCTION_CONTRACTS.items():
        if f is not lf.LLMFunction.ASSESS_PATIENT_CONTEXT:
            assert "acute_findings" not in contract.schema.get("properties", {}), f


def test_a_structured_case_is_still_assessed_for_acute_risk() -> None:
    """A well-structured patient must not skip the ONLY acute-risk stage.

    The hole this test was written to expose: `route()` omitted
    ASSESS_PATIENT_CONTEXT whenever the structured record looked complete, so
    no model ever applied the acute-danger policy to that patient — and the
    engine can only fire on findings the assessment produced, with silence
    evaluating to PROCEED. The best-documented patients got the least
    screening. Assessment is now unconditional.
    """
    clean = fr.assess_structured_data(
        has_diagnosis=True,
        has_body_region=True,
        has_laterality=True,
        medication_count=3,
        allergy_count=1,
        comorbidity_count=2,
        contraindication_count=1,
        has_functional_status=True,
        narrative_words=0,
        unresolved_contradictions=0,
        missing_critical_information=0,
    )
    decision = fr.route(assessment=clean, planned_queries=[{"domain": "exercise"}])
    assert decision.calls(lf.LLMFunction.ASSESS_PATIENT_CONTEXT)
    assert decision.functions == (
        lf.LLMFunction.ASSESS_PATIENT_CONTEXT,
        lf.LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN,
        lf.LLMFunction.VERIFY_COMPLETE_ARTIFACT,
    )
    assert decision.logical_stage_count == 3


def _bundle_with_a_blocking_rule() -> pb.VersionedPolicyBundle:
    return pb.VersionedPolicyBundle(
        policy_version="test-1",
        effective_date=date(2026, 1, 1),
        approved_by="clinician-under-test",
        acute_danger_taxonomy=(
            pb.AcuteDangerCategory(
                rule_id="ACUTE_RULE_X",
                label="a danger the clinician says must BLOCK",
                disposition="BLOCK",
                uncertain_disposition="HOLD",
            ),
        ),
        provider_privacy_policies=(
            pb.ProviderPrivacyPolicy(
                provider="p", allowed_classifications=frozenset({"CLINICAL_REQUIRED"})
            ),
        ),
    )


def test_the_engine_proceeds_when_the_acute_taxonomy_is_never_adjudicated() -> None:
    """Silence is treated as safety.

    `evaluate_acute_findings` iterates the findings it is GIVEN. A bundle rule
    that nothing reported is never evaluated, so a run in which the acute stage
    did not happen — or in which the model simply omitted the rule — reaches
    PROCEED with a BLOCK-level rule on the books.
    """
    bundle = _bundle_with_a_blocking_rule()
    findings, disposition = pe.evaluate_acute_findings(bundle, [])
    assert findings == []
    assert disposition == "PROCEED"

    result = pe.evaluate(bundle, provider="p", acute_findings=())
    assert result.disposition == "PROCEED"
    assert result.of_kind("ACUTE_SIGNAL_PRESENT") == []


def test_the_engine_has_no_coverage_check_over_the_taxonomy() -> None:
    """There is no rule kind that fires when a declared danger went unassessed."""
    assert "ACUTE_RULE_NOT_ASSESSED" not in pb.RULE_KINDS
    src = inspect.getsource(pe.evaluate_acute_findings)
    # The function never consults the taxonomy for completeness; it only grades
    # rows handed to it.
    assert "acute_danger_taxonomy" not in src
    assert "for row in acute_findings" in src


def test_a_bundle_with_no_clinical_data_leaves_the_acute_path_inert() -> None:
    """The engine is generic, and nothing yet supplies it clinical meaning.

    A bundle built from a minimal payload validates and carries an EMPTY acute
    taxonomy and no required facts, so the acute path grades nothing.

    NOTE the masking effect measured here: the whole-pass `evaluate()` still
    returns BLOCK for such a bundle — but for an unrelated reason (no provider
    privacy policy is configured), not because acute safety was checked. A
    reviewer who tests only the top-level disposition would conclude the acute
    path is fail-closed when it is inert.
    """
    empty = pb.bundle_from_payload(
        {
            "policy_version": "v0",
            "effective_date": "2026-01-01",
            "approved_by": "nobody-yet",
            "schema_version": pb.BUNDLE_SCHEMA_VERSION,
        }
    )
    assert empty.acute_danger_taxonomy == ()
    assert empty.required_patient_facts == ()
    # The acute path itself: nothing to grade, nothing graded.
    assert pe.evaluate_acute_findings(empty, ()) == ([], "PROCEED")

    whole = pe.evaluate(empty, provider="p", acute_findings=())
    assert whole.disposition == "BLOCK"
    assert [f.rule_kind for f in whole.findings] == ["PRIVACY_FIELD_NOT_ALLOWED"]
    assert whole.of_kind("ACUTE_SIGNAL_PRESENT") == []

    # With a provider policy configured, the masking disappears and the empty
    # acute taxonomy proceeds.
    configured = pb.bundle_from_payload(
        {
            "policy_version": "v0",
            "effective_date": "2026-01-01",
            "approved_by": "nobody-yet",
            "schema_version": pb.BUNDLE_SCHEMA_VERSION,
            "provider_privacy_policies": [
                {"provider": "p", "allowed_classifications": ["CLINICAL_REQUIRED"]}
            ],
        }
    )
    assert pe.evaluate(configured, provider="p", acute_findings=()).disposition == "PROCEED"


def test_an_unassessed_rule_id_does_hold_when_it_is_reported() -> None:
    """The one-way valve works — but only for rules that were REPORTED."""
    bundle = _bundle_with_a_blocking_rule()
    _, disposition = pe.evaluate_acute_findings(
        bundle, [{"rule_id": "SOME_RULE_THE_BUNDLE_NEVER_DECLARED", "state": "UNCERTAIN"}]
    )
    assert disposition == "HOLD"
    assert (
        pe.enforce_disposition(bundle, proposed_by_model="PROCEED", policy_required="BLOCK")
        == "BLOCK"
    )


# ── ADJUDICATION (a): can claim_grounding and plan_generation merge? ───────


GROUNDED_OWNED_PLAN_FIELDS = (
    "medication_schedule",
    "drug_interactions",
    "diet_plan",
    "safety_alerts",
    "claim_provenance",
)
GROUNDED_OWNED_PHASE_FIELDS = (
    "phase_name",
    "duration",
    "goal",
    "entry_criteria",
    "progression_criteria",
    "regression_criteria",
)


def test_the_authoring_schema_still_demands_the_fields_the_server_overwrites() -> None:
    """The author is REQUIRED to write phase text that is then replaced."""
    from app.features.plan_generation.application.llm_functions import plan_tool_schema

    phase_item = plan_tool_schema()["properties"]["phases"]["items"]
    required = set(phase_item["required"])
    # phase_name, duration and goal are mandatory model output AND are
    # unconditionally replaced by `apply_grounded_claims`.
    overwritten_but_required = required & set(GROUNDED_OWNED_PHASE_FIELDS)
    assert overwritten_but_required == {"phase_name", "duration", "goal"}, sorted(
        overwritten_but_required
    )


def test_the_candidate_author_call_carries_provenance_per_statement() -> None:
    """A single origin-typed author call CAN keep provenance: the schema has it."""
    statement = lf.GROUNDED_REHAB_PLAN_SCHEMA["properties"]["statements"]["items"]
    assert set(statement["required"]) == {
        "claim_path",
        "text",
        "provenance",
        "support_state",
    }
    branches = statement["properties"]["provenance"]["anyOf"]
    channels = {channel for branch in branches for channel in branch["properties"]["channel"]["enum"]}
    assert len(branches) == len(channels)
    assert all(branch["additionalProperties"] is False and "channel" in branch["required"] for branch in branches)
    assert channels == set(lf.PROVENANCE_CHANNELS)
    # And the deterministic membership check that makes one call safe exists, and
    # runs where the citations do: per claim, at admission (ledger C8-4).
    from types import SimpleNamespace

    from app.features.plan_generation.application.pipeline.admission import AdmissionMixin

    _, withheld, _ = AdmissionMixin()._admit_statements(
        [
            {
                "claim_path": "phases.0.goal",
                "provenance": {"channel": "GENERAL_EVIDENCE", "evidence_id": "12345678", "pmid": "999"},
            }
        ],
        [SimpleNamespace(pmid="12345678")],
        [],
    )
    assert withheld == [("phases.0.goal", "EVIDENCE_NOT_VERIFIED")]


# ── the target's own bound, stated as data ────────────────────────────────


def test_the_bound_is_three_layers_and_there_is_no_fourth() -> None:
    """The 4-stage case this test once asserted has been designed away.

    Query planning was a second reading of a case layer 1 had already read, so
    it is gone as a call; repair is an operation inside layer 3 rather than a
    layer of its own. Every case now gets exactly three.
    """
    assert lf.LOGICAL_LAYERS == 3
    assert lf.MAX_BOUNDED_REPAIRS == 1
    from app.features.plan_generation.application.generation_strategy import STAGES_BY_STRATEGY
    assert len(STAGES_BY_STRATEGY["three_stage"]) == 3
    assert len(STAGES_BY_STRATEGY["single_llm"]) == 2
    assert {function.value for function in lf.LLMFunction} == set().union(*STAGES_BY_STRATEGY.values())
    for shape in (
        fr.assess_structured_data(narrative_words=945),
        fr.assess_structured_data(narrative_words=5000, unresolved_contradictions=3),
        fr.assess_structured_data(has_diagnosis=True, has_body_region=True),
    ):
        decision = fr.route(assessment=shape)
        assert decision.logical_stage_count == 3
        assert decision.exceeds_target is False


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
