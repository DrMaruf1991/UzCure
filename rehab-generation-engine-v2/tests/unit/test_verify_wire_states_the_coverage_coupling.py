"""What the VERIFY wire admits is exactly what the server grades (staging 2026-10-12).

Eight live generations on staging a9d9869 (signed policy, evidence_need_contract typed-v1, so
explicit_need_states) ended stopped_technical / GENERATION_DRAFT_MODEL_OUTPUT_UNUSABLE at VERIFY,
missing_required_fields: recommendation_coverage.validate_states refused "Independent coverage
state contradicts the verification verdict". The model returned clinical claims (safety_alerts,
reassessment, uncertainty, omitted_sections) as verdict SUPPORTED with requirement_state
PATIENT_FACT_MISSING / CLINICAL_EVIDENCE_GAP (10 rows over 8 jobs, owner-approved read).

The coupling (SUPPORTED <=> SUPPORTED, except server localization disclosures) was encoded only
in the per-batch verifier_source_contract; since S8 (17afd1e) every job sends ONE generic wire
schema (wire_coverage_schema) and that contract is no longer sent, so the coupling lived only in
prompt prose while the grader enforced it. The fixture provider always pairs them, so no gate saw it.
"""

from __future__ import annotations

import itertools

import pytest
from jsonschema import Draft202012Validator

from app.features.plan_generation.application.pipeline.verification import ARTIFACT_VERIFICATION_SCHEMA
from app.features.plan_generation.application.recommendation_coverage import (
    VERIFIER_NEED_STATES,
    validate_states,
    wire_coverage_schema,
)

GAPS = [s for s in VERIFIER_NEED_STATES if s != "SUPPORTED"]


def _answer(claim_path: str, verdict: str, state: str, sources: list | None = None) -> dict:
    from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION

    return {
        "contract_version": CONTRACT_VERSION, "policy_version": "x", "possibly_missing_domains": [],
        "verdicts": [{
            "claim_path": claim_path, "verdict": verdict, "reason_codes": [],
            "source_ids": list(sources) if sources is not None else (["fact-1"] if (verdict, state) == ("SUPPORTED", "SUPPORTED") and not claim_path.startswith("statements.disclosure_") else []),
            "repairable": False, "requirement_state": state, "associated_need_ids": [],
        }],
    }


def _admitted(answer: dict) -> bool:
    return not list(Draft202012Validator(wire_coverage_schema(ARTIFACT_VERIFICATION_SCHEMA)).iter_errors(answer))


@pytest.mark.parametrize("path", ["safety_alerts.0", "reassessment.1", "uncertainty.2", "omitted_sections.0",
                                  "phases.0.exercises.1.name"])
@pytest.mark.parametrize("state", GAPS)
def test_a_supported_clinical_claim_cannot_carry_an_unresolved_requirement(path, state):
    assert not _admitted(_answer(path, "SUPPORTED", state))


def test_a_plainly_valid_answer_is_admitted():
    """Without this, every 'not admitted' assertion could pass for an unrelated schema error."""
    assert _admitted(_answer("phases.0.goal", "SUPPORTED", "SUPPORTED"))


def test_a_refused_claim_cannot_be_called_supported_coverage():
    verdicts = ARTIFACT_VERIFICATION_SCHEMA["properties"]["verdicts"]["items"]["properties"]["verdict"]["enum"]
    for verdict in verdicts:
        if verdict != "SUPPORTED":
            assert not _admitted(_answer("phases.0.goal", verdict, "SUPPORTED")), verdict
            assert _admitted(_answer("phases.0.goal", verdict, "CLINICAL_EVIDENCE_GAP")), verdict


def test_the_localization_exception_stays_expressible():
    """A server localization disclosure: the verdict judges translation fidelity, the state the gap
    the warning is about (recommendation_coverage.COVERAGE_PROMPT); 81 such rows in the 8 live jobs."""
    for state in GAPS:
        assert _admitted(_answer("statements.disclosure_abc123", "SUPPORTED", state))
    assert _admitted(_answer("statements.disclosure_abc123", "SUPPORTED", "SUPPORTED"))


def test_every_clinical_answer_the_wire_admits_passes_the_server_grade():
    verdicts = ARTIFACT_VERIFICATION_SCHEMA["properties"]["verdicts"]["items"]["properties"]["verdict"]["enum"]
    for verdict, state in itertools.product(verdicts, VERIFIER_NEED_STATES):
        answer = _answer("phases.0.goal", verdict, state)
        if _admitted(answer):
            assert validate_states(answer["verdicts"]) is None, (verdict, state)


def test_the_wire_stays_one_schema_for_every_job_and_survives_strict_conversion():
    """S8: no claim path, source id or need id enumerated; the coupling is branch structure only."""
    from app.features.plan_generation.infrastructure.openai_provider import _to_openai_strict_schema

    wire = wire_coverage_schema(ARTIFACT_VERIFICATION_SCHEMA)
    branches = wire["properties"]["verdicts"]["items"]["anyOf"]
    assert len(branches) == 3
    for branch in branches:
        props = branch["properties"]
        assert "enum" not in props["claim_path"] and "enum" not in props["source_ids"]["items"]
        assert "enum" not in props["associated_need_ids"]["items"]
    strict = _to_openai_strict_schema(wire)
    assert len(strict["properties"]["verdicts"]["items"]["anyOf"]) == 3
    for branch in strict["properties"]["verdicts"]["items"]["anyOf"]:
        assert branch.get("additionalProperties") is False


def test_a_supported_clinical_claim_rests_on_a_cited_source():
    """build_coverage marks a SUPPORTED server leaf without a source TECHNICAL_FAILURE and the run stops
    (staging 550f427: uncertainty, omitted_sections, post_discharge_cap_weeks on 4/4 jobs)."""
    assert not _admitted(_answer("uncertainty.0", "SUPPORTED", "SUPPORTED", sources=[]))
    assert not _admitted(_answer("plan_metadata.post_discharge_cap_weeks", "SUPPORTED", "SUPPORTED", sources=[]))
    assert _admitted(_answer("uncertainty.0", "SUPPORTED", "SUPPORTED", sources=["fact-3"]))


def test_a_localization_disclosure_cites_nothing_its_source_is_bound_by_the_server():
    for state in VERIFIER_NEED_STATES:
        assert _admitted(_answer("statements.disclosure_abc123", "SUPPORTED", state, sources=[])), state
    # A disclosure stating the gap its warning names cites nothing; SUPPORTED/SUPPORTED with a citation
    # matches the plain supported branch (no negative lookahead on the wire) and is judged by the
    # membership gate; disclosures are not server leaves, so build_coverage never grades them.
    for state in GAPS:
        assert not _admitted(_answer("statements.disclosure_abc123", "SUPPORTED", state, sources=["12345678"])), state


def test_a_refusal_may_cite_nothing():
    assert _admitted(_answer("phases.0.goal", "UNSUPPORTED", "CLINICAL_EVIDENCE_GAP", sources=[]))
