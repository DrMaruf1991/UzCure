"""The LLM-centred architecture: the model interprets, the policy engine enforces.

Revised to the three-layer specification of 2026-09-03. What these tests hold:

* exactly THREE logical layers exist and no fourth can appear;
* the bounded repair belongs to layer 3 and is typed so it cannot become one;
* the layer count is stated as data so it can be asserted rather than hoped for;
* clinical meaning lives in a versioned, hashed, attributable bundle, and the
  engine that enforces it carries none of its own;
* a HOLD or BLOCK required by policy can never become PROCEED, whatever the
  model proposed;
* a field nobody classified blocks provider dispatch instead of defaulting to
  harmless;
* a citation is accepted only when its id and PMID are in the pack the backend
  retrieved, and a patient fact never becomes supported by attaching
  literature to it;
* every way a model call can fail resolves to HOLD or technical failure, never
  to permission.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from app.features.plan_generation.application.function_router import (
    REPAIRABLE_VERDICTS,
    UNREPAIRABLE_VERDICTS,
    assess_structured_data,
    needs_extraction,
    needs_repair,
    route,
)
from app.features.plan_generation.application.llm_functions import (
    ARTIFACT_REPAIR_SCHEMA,
    ARTIFACT_VERDICTS,
    ARTIFACT_VERIFICATION_SCHEMA,
    ASSESS_PATIENT_CONTEXT_PROMPT,
    AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT,
    CONTRACT_VERSION,
    FUNCTION_CONTRACTS,
    GROUNDED_REHAB_PLAN_SCHEMA,
    BOUNDED_REPAIR_CONTRACT,
    LOGICAL_LAYERS,
    MAX_LOGICAL_STAGES_BEFORE_REPAIR,
    MAX_BOUNDED_REPAIRS,
    LayerOperation,
    PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
    REPAIR_REJECTED_ARTIFACT_PATHS_PROMPT,
    VERIFY_COMPLETE_ARTIFACT_PROMPT,
    LLMFunction,
)
from app.features.plan_generation.policy import failure_policy as fp
from app.features.plan_generation.policy.bundle import (
    BUNDLE_SCHEMA_VERSION,
    AcuteDangerCategory,
    BundleRecord,
    PolicyBundleError,
    ProviderPrivacyPolicy,
    VersionedPolicyBundle,
    bundle_from_payload,
    select_effective,
    validate_bundle_payload,
    verify_bundle_integrity,
)
from app.features.plan_generation.policy.engine import (
    contradiction_disposition,
    enforce_disposition,
    evaluate,
    evaluate_acute_findings,
    evaluate_citations,
    evaluate_registry,
    evaluate_required_facts,
    provider_dispatch_permitted,
    stricter,
)

STRUCTURED = dict(
    has_diagnosis=True,
    has_body_region=True,
    has_laterality=True,
    medication_count=2,
    allergy_count=1,
    comorbidity_count=2,
    contraindication_count=1,
    has_functional_status=True,
    narrative_words=0,
)
QUERIES = [{"domain": "exercise"}, {"domain": "drug_interaction"}]

# A bundle built from data, the way a real one arrives from a controlled table.
# The values below are arbitrary test policy, and that is the point: none of
# them lives in the engine.
BUNDLE_PAYLOAD = {
    "policy_version": "test-1",
    "effective_date": "2026-01-01",
    "approved_by": "clinical-director-of-record",
    "schema_version": BUNDLE_SCHEMA_VERSION,
    # Fact category codes (fact_categories.py).
    "required_patient_facts": ["index_condition", "functional_status"],
    "contradiction_policy": {"laterality": "BLOCK", "medication": "HOLD"},
    "acute_danger_taxonomy": [
        {
            "rule_id": "R-1",
            "label": "policy category one",
            "disposition": "BLOCK",
            "uncertain_disposition": "HOLD",
        },
        {
            "rule_id": "R-2",
            "label": "policy category two",
            "disposition": "HOLD",
            "uncertain_disposition": "HOLD",
        },
    ],
    "provider_privacy_policies": [
        {
            "provider": "configured-provider",
            "allowed_classifications": [
                "CLINICAL_REQUIRED",
                "CLINICAL_OPTIONAL",
                "QUASI_IDENTIFIER",
            ],
        }
    ],
    "field_classification_map": {
        "diagnosis": "CLINICAL_REQUIRED",
        "patient_name": "DIRECT_IDENTIFIER",
    },
}


@pytest.fixture()
def bundle() -> VersionedPolicyBundle:
    return bundle_from_payload(BUNDLE_PAYLOAD)


# ── the five functions ─────────────────────────────────────────────────────
def test_there_are_exactly_three_logical_layers_and_no_fourth():
    assert LOGICAL_LAYERS == 3
    assert MAX_BOUNDED_REPAIRS == 1
    assert len(list(LLMFunction)) == LOGICAL_LAYERS
    assert set(FUNCTION_CONTRACTS) == set(LLMFunction)
    assert [f.value for f in LLMFunction] == [
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ]


def test_every_layer_runs_for_every_patient():
    """All three, always. The repair is the only conditional thing, and it is
    an operation of layer 3 rather than a layer."""
    always = {f for f, c in FUNCTION_CONTRACTS.items() if c.always_called}
    assert always == set(LLMFunction)
    assert BOUNDED_REPAIR_CONTRACT.always_called is False
    assert LayerOperation.BOUNDED_REPAIR.layer is LLMFunction.VERIFY_COMPLETE_ARTIFACT


def test_every_function_carries_a_versioned_contract_and_a_closed_schema():
    for function, contract in FUNCTION_CONTRACTS.items():
        assert contract.version == CONTRACT_VERSION
        assert contract.schema["additionalProperties"] is False


@pytest.mark.parametrize(
    "prompt,required",
    [
        (
            ASSESS_PATIENT_CONTEXT_PROMPT,
            [
                "Do not silently resolve contradictions",
                "Do not decide whether disclosure is authorized",
                # The evidence questions live here now, and layer 1 may not
                # answer them: it names what to search for and never a citation.
                "You never return a PMID, an evidence id, a registry id or an article",
                "There is no second planning call to escalate to.",
            ],
        ),
        (
            AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT,
            [
                "Author the complete plan in every state.",
                "provenance channel",
            ],
        ),
        (
            VERIFY_COMPLETE_ARTIFACT_PROMPT,
            [
                "You are an independent clinical artifact adjudicator.",
                "Do not rewrite the plan",
            ],
        ),
        (
            REPAIR_REJECTED_ARTIFACT_PATHS_PROMPT,
            [
                "Repair only the paths rejected by ARTIFACT_VERIFICATION.",
                "Do not modify accepted paths",
            ],
        ),
    ],
)
def test_the_prompts_carry_their_specified_constraints(prompt, required):
    for line in required:
        assert line in prompt, line


def test_the_verdict_vocabulary_is_the_specified_one():
    assert set(ARTIFACT_VERDICTS) == {
        "SUPPORTED",
        "UNSUPPORTED",
        "CONTRADICTED",
        "NOT_APPLICABLE",
        "PATIENT_FACT_MISMATCH",
        "REGISTRY_MISMATCH",
        "POLICY_VIOLATION",
        "LANGUAGE_MEANING_ERROR",
        "INSUFFICIENT_INFORMATION",
    }


def test_an_assessed_fact_cannot_omit_its_source():
    item = PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["facts"]["items"]
    assert "source_id" in item["required"]


def test_a_query_must_carry_its_drug_list_because_the_cache_key_uses_it():
    query = PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["evidence_queries"]["items"]
    assert "drugs" in query["required"]


def test_a_verifier_verdict_answers_one_named_claim():
    verdict = ARTIFACT_VERIFICATION_SCHEMA["properties"]["verdicts"]["items"]
    assert "claim_path" in verdict["required"]
    assert "verdict" in verdict["required"]


def test_a_repair_is_confined_to_the_paths_it_was_given():
    patch = ARTIFACT_REPAIR_SCHEMA["properties"]["patches"]["items"]
    assert "claim_path" in patch["required"]
    assert "action" in patch["required"]


def test_the_plan_schema_is_closed_against_invented_top_level_keys():
    assert GROUNDED_REHAB_PLAN_SCHEMA["additionalProperties"] is False


# ── routing: fewer than four ───────────────────────────────────────────────
def test_every_case_gets_all_three_layers_whatever_its_shape():
    """The best-documented patient is assessed too.

    Routing around the assessment for a complete structured record made the
    ONLY acute-risk analysis skippable, and skippable precisely for the records
    that read most confidently.
    """
    for shape in (
        assess_structured_data(**STRUCTURED),
        assess_structured_data(narrative_words=945),
        assess_structured_data(narrative_words=5000, unresolved_contradictions=2),
    ):
        decision = route(assessment=shape)
        assert decision.functions == tuple(LLMFunction)
        assert decision.logical_stage_count == LOGICAL_LAYERS
        assert decision.exceeds_target is False
        assert "layer 1, always" in decision.reasons[LLMFunction.ASSESS_PATIENT_CONTEXT.value]


def test_the_ceiling_is_three_and_the_log_says_so():
    assert MAX_LOGICAL_STAGES_BEFORE_REPAIR == LOGICAL_LAYERS == 3
    fields = route(assessment=assess_structured_data()).as_log_fields()
    assert "logical_layers=3" in fields
    assert "ceiling=3" in fields
    assert "exceeds_target=False" in fields


def test_repair_is_never_a_layer():
    decision = route(assessment=assess_structured_data(narrative_words=5000))
    assert LayerOperation.BOUNDED_REPAIR.value not in [f.value for f in decision.functions]
    assert len(decision.functions) == 3


@pytest.mark.parametrize(
    "kwargs,fragment",
    [
        (dict(has_body_region=True), "no structured diagnosis"),
        (dict(has_diagnosis=True), "no structured body region"),
        (dict(**STRUCTURED, unresolved_contradictions=1), "unresolved contradiction"),
        (dict(**STRUCTURED, missing_critical_information=2), "critical information missing"),
    ],
)
def test_assessment_is_required_for_the_reason_it_states(kwargs, fragment):
    needed, why = needs_extraction(assess_structured_data(**kwargs))
    assert needed is True
    assert fragment in why


# ── repair once, and never for what cannot be repaired ────────────────────
def test_every_verdict_is_classified_exactly_once():
    assert not (REPAIRABLE_VERDICTS & UNREPAIRABLE_VERDICTS)
    assert REPAIRABLE_VERDICTS | UNREPAIRABLE_VERDICTS | {"SUPPORTED"} == set(ARTIFACT_VERDICTS)


@pytest.mark.parametrize("verdict", ["CONTRADICTED", "INSUFFICIENT_INFORMATION", "POLICY_VIOLATION"])
def test_an_unrepairable_verdict_is_withheld_and_never_repaired(verdict):
    """It is not repaired, and it no longer cancels the repair of the others.

    CONTRACT CHANGED 2026-09-07, with evidence: `fail closed` here threw away the
    one bounded repair the moment ANY claim was unrepairable, and the run then
    held with everything withheld (staging job cd3d6c98: "1 claim(s) cannot be
    repaired (['omitted_sections.0']); fail closed", a complete English plan
    lost). The unrepairable claim is withheld downstream exactly as before.
    """
    # nothing repairable beside it: no repair is bought
    call, why, paths = needs_repair([{"claim_path": "b", "verdict": verdict}])
    assert call is False
    assert paths == []
    assert "cannot be repaired" in why and "withheld" in why

    # a repairable claim beside it is still repaired; the unrepairable one is not
    call, why, paths = needs_repair(
        [{"claim_path": "a", "verdict": "UNSUPPORTED", "repairable": True}, {"claim_path": "b", "verdict": verdict}]
    )
    assert call is True
    assert paths == ["a"], "only the repairable path is sent"
    assert "unrepairable" in why


def test_a_repairable_verdict_names_the_paths_to_repair():
    call, _why, paths = needs_repair(
        [
            {"claim_path": "a", "verdict": "UNSUPPORTED", "repairable": True},
            {"claim_path": "b", "verdict": "SUPPORTED"},
        ]
    )
    assert call is True
    assert paths == ["a"]


# ── the bundle: versioned, attributable, hashed ───────────────────────────
def test_a_bundle_without_an_approver_is_refused():
    with pytest.raises(PolicyBundleError) as exc:
        bundle_from_payload({**BUNDLE_PAYLOAD, "approved_by": ""})
    assert "approved_by" in str(exc.value)


def test_a_bundle_of_the_wrong_schema_version_is_refused():
    with pytest.raises(PolicyBundleError):
        validate_bundle_payload({**BUNDLE_PAYLOAD, "schema_version": "something-else"})


def test_the_same_policy_always_hashes_the_same_and_a_change_changes_it(bundle):
    again = bundle_from_payload(BUNDLE_PAYLOAD)
    assert bundle.policy_hash() == again.policy_hash()
    changed = bundle_from_payload({**BUNDLE_PAYLOAD, "required_patient_facts": ["index_condition"]})
    assert changed.policy_hash() != bundle.policy_hash()


def test_a_bundle_altered_after_approval_fails_its_integrity_check(bundle):
    verify_bundle_integrity(bundle, bundle.policy_hash())
    with pytest.raises(PolicyBundleError) as exc:
        verify_bundle_integrity(bundle, "0" * 64)
    assert "altered" in str(exc.value)


def test_the_version_in_force_on_a_date_is_selectable(bundle):
    older = bundle_from_payload(
        {**BUNDLE_PAYLOAD, "policy_version": "old", "effective_date": "2025-01-01"}
    )
    records = [
        BundleRecord(
            bundle=older,
            policy_hash=older.policy_hash(),
            published_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
        ),
        BundleRecord(
            bundle=bundle,
            policy_hash=bundle.policy_hash(),
            published_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        ),
    ]
    assert select_effective(records, on=date(2025, 6, 1)).bundle.policy_version == "old"
    assert select_effective(records, on=date(2026, 6, 1)).bundle.policy_version == "test-1"
    with pytest.raises(PolicyBundleError):
        select_effective(records, on=date(2024, 1, 1))


def test_a_provider_policy_can_never_allow_an_unclassified_field():
    with pytest.raises(PolicyBundleError) as exc:
        ProviderPrivacyPolicy(
            provider="p", allowed_classifications=frozenset({"UNKNOWN_CLASSIFICATION"})
        )
    assert "UNKNOWN_CLASSIFICATION" in str(exc.value)


def test_direct_identifiers_need_an_explicit_policy_decision():
    with pytest.raises(PolicyBundleError):
        ProviderPrivacyPolicy(
            provider="p", allowed_classifications=frozenset({"DIRECT_IDENTIFIER"})
        )
    allowed = ProviderPrivacyPolicy(
        provider="p",
        allowed_classifications=frozenset({"DIRECT_IDENTIFIER"}),
        allow_direct_identifiers=True,
    )
    assert allowed.allow_direct_identifiers is True


def test_an_acute_category_must_use_a_known_disposition():
    with pytest.raises(PolicyBundleError):
        AcuteDangerCategory(
            rule_id="R", label="l", disposition="MAYBE", uncertain_disposition="HOLD"
        )


# ── the engine: the one-way disposition valve ────────────────────────────
def test_a_policy_hold_can_never_become_proceed(bundle):
    assert enforce_disposition(bundle, proposed_by_model="PROCEED", policy_required="HOLD") == "HOLD"
    assert (
        enforce_disposition(bundle, proposed_by_model="PROCEED", policy_required="BLOCK") == "BLOCK"
    )
    assert enforce_disposition(bundle, proposed_by_model="HOLD", policy_required="BLOCK") == "BLOCK"


def test_a_model_raising_the_alarm_is_respected(bundle):
    assert (
        enforce_disposition(bundle, proposed_by_model="BLOCK", policy_required="PROCEED") == "BLOCK"
    )
    assert enforce_disposition(bundle, proposed_by_model="HOLD", policy_required="PROCEED") == "HOLD"


def test_a_disposition_nobody_recognises_holds(bundle):
    assert (
        enforce_disposition(bundle, proposed_by_model="DEFINITELY_FINE", policy_required="PROCEED")
        == "HOLD"
    )
    assert stricter("PROCEED", "nonsense") == "HOLD"


def test_the_acute_decision_comes_from_the_bundle_not_the_model(bundle):
    findings, disposition = evaluate_acute_findings(
        bundle, [{"rule_id": "R-1", "state": "PRESENT", "source_ids": ["s1"]}]
    )
    assert disposition == "BLOCK"
    assert findings[0].policy_rule_id == "R-1"

    _findings, disposition = evaluate_acute_findings(
        bundle, [{"rule_id": "R-1", "state": "UNCERTAIN", "source_ids": []}]
    )
    assert disposition == "HOLD", "the bundle decides what uncertainty means"

    findings, disposition = evaluate_acute_findings(
        bundle, [{"rule_id": "R-1", "state": "ABSENT", "source_ids": []}]
    )
    assert disposition == "PROCEED"
    assert findings == []


def test_a_rule_id_the_policy_does_not_know_holds(bundle):
    _findings, disposition = evaluate_acute_findings(
        bundle, [{"rule_id": "R-99", "state": "PRESENT", "source_ids": []}]
    )
    assert disposition == "HOLD"


def test_a_finding_that_cites_no_rule_holds(bundle):
    findings, disposition = evaluate_acute_findings(
        bundle, [{"rule_id": "", "state": "PRESENT", "source_ids": []}]
    )
    assert disposition == "HOLD"
    assert findings


# ── the engine: required facts, contradictions ───────────────────────────
def test_a_policy_required_fact_that_is_missing_is_named(bundle):
    findings = evaluate_required_facts(bundle, ["index_condition"])
    assert [f.subject for f in findings] == ["functional_status"]
    assert findings[0].rule_kind == "REQUIRED_FACT_MISSING"


def test_a_contradiction_takes_the_disposition_its_kind_carries(bundle):
    assert contradiction_disposition(bundle, [{"kind": "laterality"}]) == "BLOCK"
    assert contradiction_disposition(bundle, [{"kind": "medication"}]) == "HOLD"
    # A kind the policy does not name cannot be graded, so it holds.
    assert contradiction_disposition(bundle, [{"kind": "something_new"}]) == "HOLD"
    assert contradiction_disposition(bundle, []) == "PROCEED"


# ── the engine: privacy blocks dispatch ─────────────────────────────────
def test_a_field_the_provider_may_not_receive_blocks_dispatch(bundle):
    permitted, findings = provider_dispatch_permitted(
        bundle,
        provider="configured-provider",
        classifications=[{"field": "patient_name", "classification": "DIRECT_IDENTIFIER"}],
    )
    assert permitted is False
    assert findings[0].rule_kind == "PRIVACY_FIELD_NOT_ALLOWED"


def test_a_field_nobody_classified_blocks_dispatch(bundle):
    permitted, findings = provider_dispatch_permitted(
        bundle,
        provider="configured-provider",
        classifications=[{"field": "mystery", "classification": "UNKNOWN_CLASSIFICATION"}],
    )
    assert permitted is False
    assert "UNKNOWN_CLASSIFICATION" in findings[0].detail


def test_an_unconfigured_provider_blocks_dispatch(bundle):
    permitted, findings = provider_dispatch_permitted(
        bundle, provider="some-other-provider", classifications=[]
    )
    assert permitted is False
    assert findings


def test_permitted_classifications_pass(bundle):
    permitted, findings = provider_dispatch_permitted(
        bundle,
        provider="configured-provider",
        classifications=[{"field": "diagnosis", "classification": "CLINICAL_REQUIRED"}],
    )
    assert permitted is True
    assert findings == []


# ── the engine: citations must be in the pack ──────────────────────────
PACK_IDS = ["E1", "E2"]
PACK_PMIDS = ["27145936", "31662037"]
FACT_IDS = ["F1"]
REG_IDS = ["R1"]
RULE_IDS = ["D1"]


def _statement(path, channel, **prov):
    return {
        "claim_path": path,
        "text": "t",
        "support_state": "SUPPORTED",
        "provenance": {"channel": channel, **prov},
    }


def _citations(statements):
    return evaluate_citations(
        statements,
        evidence_ids=PACK_IDS,
        evidence_pmids=PACK_PMIDS,
        patient_fact_ids=FACT_IDS,
        registry_ids=REG_IDS,
        derivation_rule_ids=RULE_IDS,
    )


def test_a_citation_from_the_pack_passes():
    assert _citations([_statement("a", "GENERAL_EVIDENCE", evidence_id="E1", pmid="27145936")]) == []


def test_a_fabricated_pmid_is_rejected():
    findings = _citations([_statement("a", "GENERAL_EVIDENCE", evidence_id="E1", pmid="99999999")])
    assert [f.rule_kind for f in findings] == ["EVIDENCE_NOT_VERIFIED"]


def test_an_evidence_id_that_was_never_supplied_is_rejected():
    findings = _citations([_statement("a", "GENERAL_EVIDENCE", evidence_id="E9", pmid="27145936")])
    assert findings and findings[0].rule_kind == "EVIDENCE_NOT_VERIFIED"


def test_a_patient_fact_never_becomes_supported_by_attaching_literature():
    findings = _citations([_statement("a", "PATIENT_FACT", patient_fact_id="F1", pmid="27145936")])
    assert findings and "PMID" in findings[0].detail


def test_a_general_evidence_claim_with_no_pmid_is_rejected():
    findings = _citations([_statement("a", "GENERAL_EVIDENCE", evidence_id="E1")])
    assert findings and findings[0].rule_kind == "EVIDENCE_NOT_VERIFIED"


def test_an_unknown_provenance_channel_is_rejected():
    findings = _citations([_statement("a", "VIBES", evidence_id="E1")])
    assert findings


def test_a_registry_id_that_does_not_exist_is_rejected():
    findings = evaluate_registry([{"registry_id": "NOPE"}], registry_ids=REG_IDS)
    assert [f.rule_kind for f in findings] == ["REGISTRY_ID_INVALID"]


def test_an_exercise_that_cites_no_registry_row_is_rejected():
    findings = evaluate_registry([{"registry_id": ""}], registry_ids=REG_IDS)
    assert findings and findings[0].rule_kind == "REGISTRY_ID_INVALID"


def test_a_registry_id_that_exists_passes():
    assert evaluate_registry([{"registry_id": "R1"}], registry_ids=REG_IDS) == []


# ── the whole engine pass ──────────────────────────────────────────────
def test_a_clean_artifact_proceeds(bundle):
    result = evaluate(
        bundle,
        provider="configured-provider",
        present_fact_categories=["index_condition", "functional_status"],
        field_classifications=[{"field": "diagnosis", "classification": "CLINICAL_REQUIRED"}],
        statements=[_statement("a", "GENERAL_EVIDENCE", evidence_id="E1", pmid="27145936")],
        exercises=[{"registry_id": "R1"}],
        evidence_ids=PACK_IDS,
        evidence_pmids=PACK_PMIDS,
        patient_fact_ids=FACT_IDS,
        registry_ids=REG_IDS,
        derivation_rule_ids=RULE_IDS,
        model_proposed_disposition="PROCEED",
    )
    assert result.ok
    assert result.disposition == "PROCEED"
    assert result.policy_version == "test-1"
    assert len(result.policy_hash) == 64


def test_a_privacy_violation_blocks_even_when_the_model_proposed_proceed(bundle):
    result = evaluate(
        bundle,
        provider="configured-provider",
        present_fact_categories=["index_condition", "functional_status"],
        field_classifications=[{"field": "patient_name", "classification": "DIRECT_IDENTIFIER"}],
        model_proposed_disposition="PROCEED",
    )
    assert result.disposition == "BLOCK"
    assert result.of_kind("PRIVACY_FIELD_NOT_ALLOWED")


def test_an_unverified_citation_does_not_proceed_even_when_the_model_proposed_proceed(bundle):
    result = evaluate(
        bundle,
        provider="configured-provider",
        present_fact_categories=["index_condition", "functional_status"],
        statements=[_statement("a", "GENERAL_EVIDENCE", evidence_id="E1", pmid="99999999")],
        evidence_ids=PACK_IDS,
        evidence_pmids=PACK_PMIDS,
        model_proposed_disposition="PROCEED",
    )
    assert result.disposition in {"HOLD", "BLOCK"}
    assert result.of_kind("EVIDENCE_NOT_VERIFIED")


def test_a_missing_required_fact_does_not_proceed(bundle):
    result = evaluate(
        bundle,
        provider="configured-provider",
        present_fact_categories=["index_condition"],
        model_proposed_disposition="PROCEED",
    )
    assert result.disposition in {"HOLD", "BLOCK"}
    assert result.of_kind("REQUIRED_FACT_MISSING")


def test_the_result_records_which_policy_graded_it(bundle):
    result = evaluate(
        bundle,
        provider="configured-provider",
        present_fact_categories=["index_condition", "functional_status"],
    )
    payload = result.as_dict()
    assert payload["policy_version"] == "test-1"
    assert payload["policy_hash"]


# ── failure policy: an error is never permission ──────────────────────
def test_every_failure_resolves_to_hold_or_technical_failure():
    assert fp.every_failure_is_hold_or_technical() is True
    for kind in fp.FailureKind:
        assert fp.outcome_for(kind) in {"HOLD", "TECHNICAL_FAILURE"}
        assert fp.decide(kind).proceeds is False


def test_a_timeout_is_a_technical_failure_not_a_pass():
    decision = fp.assess_model_output(payload={"a": 1}, schema={"required": ["a"]}, timed_out=True)
    assert decision.kind is fp.FailureKind.LLM_TIMEOUT


def test_no_structured_output_is_invalid_json():
    decision = fp.assess_model_output(payload=None, schema={"required": []})
    assert decision.kind is fp.FailureKind.INVALID_JSON


def test_a_missing_required_field_is_caught_by_name():
    decision = fp.assess_model_output(payload={"a": 1}, schema={"required": ["a", "b"]})
    assert decision.kind is fp.FailureKind.MISSING_REQUIRED_FIELDS
    assert "'b'" in decision.detail


def test_an_id_the_server_never_supplied_is_a_technical_failure():
    decision = fp.assess_model_output(
        payload={"a": 1},
        schema={"required": ["a"]},
        referenced_ids=["F1", "GHOST"],
        supplied_ids=["F1"],
    )
    assert decision.kind is fp.FailureKind.UNKNOWN_ID_REFERENCED
    assert decision.outcome == "TECHNICAL_FAILURE"
    assert "GHOST" in decision.detail


def test_an_unclassified_field_holds():
    decision = fp.assess_model_output(
        payload={"a": 1},
        schema={"required": ["a"]},
        classifications=[{"field": "mystery", "classification": "UNKNOWN_CLASSIFICATION"}],
    )
    assert decision.kind is fp.FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION


def test_a_verifier_that_skips_a_claim_holds():
    decision = fp.assess_model_output(
        payload={"a": 1},
        schema={"required": ["a"]},
        submitted_claim_paths=["a", "b", "c"],
        verdicts=[{"claim_path": "a", "verdict": "SUPPORTED"}],
    )
    assert decision.kind is fp.FailureKind.VERIFIER_OMITTED_CLAIM
    assert "2 claim(s) received no verdict" in decision.detail


def test_usable_output_returns_no_failure():
    assert (
        fp.assess_model_output(
            payload={"a": 1},
            schema={"required": ["a"]},
            referenced_ids=["F1"],
            supplied_ids=["F1"],
            submitted_claim_paths=["a"],
            verdicts=[{"claim_path": "a", "verdict": "SUPPORTED"}],
            classifications=[{"field": "diagnosis", "classification": "CLINICAL_REQUIRED"}],
        )
        is None
    )


# ── no clinical policy hardcoded in the generic layers ───────────────
@pytest.mark.parametrize(
    "module",
    [
        "app/features/plan_generation/policy/engine.py",
        "app/features/plan_generation/policy/failure_policy.py",
        "app/features/plan_generation/policy/bundle.py",
        "app/features/plan_generation/application/function_router.py",
    ],
)
def test_the_generic_layers_hold_no_clinical_policy(module):
    src = (Path(__file__).resolve().parents[2] / module).read_text(encoding="utf-8")
    for token in (
        "apixaban",
        "heparin",
        "celecoxib",
        "warfarin",
        "insulin",
        "aspirin",
        "stroke",
        "arthroplasty",
        "osteoarthritis",
        "diabetes",
        "hypertension",
        "mmHg",
        "mg/kg",
    ):
        assert token.lower() not in src.lower(), f"{token!r} is clinical policy inside {module}"
