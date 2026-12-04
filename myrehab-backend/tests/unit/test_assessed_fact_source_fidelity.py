"""Offline regressions for the source boundary of newly extracted facts."""
from __future__ import annotations

import copy
import json

from jsonschema import Draft202012Validator
import pytest

from app.features.plan_generation.application.llm_functions import (
    PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
    validate_assessed_fact_source_quotes,
)


def _fact(quote: str, *, source_id: str = "case_history") -> dict:
    return {
        "category": "functional_status",
        "field": "function",
        "value": quote,
        "source_id": source_id,
        "source_quote": quote,
        "presence": "present",
        "temporality": "current",
        "certainty": "confirmed",
        "reporter": "unknown",
        "laterality": "unknown",
    }


@pytest.mark.parametrize("quote", [
    "He independently walks 60–80 metres on a level indoor surface using a quad cane.",
    "Active shoulder flexion is approximately 55 degrees and passive flexion 125 degrees.",
    "Правое плечо: активное сгибание 55°, пассивное 125°.",
    "O‘ng qo‘l kuchi 2+/5; chap qo‘l kuchi 5/5.",
    "Ўнг қўл кучи 2+/5; чап қўл кучи 5/5.",
])
def test_source_measurements_and_independence_survive_without_rewriting(quote):
    facts = [_fact(quote)]
    original = copy.deepcopy(facts)
    assert validate_assessed_fact_source_quotes(
        facts, {"case_history": "Current assessment. " + quote + " Follow-up planned."}
    ) == []
    assert facts == original
    Draft202012Validator(
        PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["facts"]["items"]
    ).validate(facts[0])


def test_layout_whitespace_can_differ_without_changing_clinical_text():
    quote = "He independently walks 60–80 metres with a cane."
    source = "He\nindependently\t walks 60–80\u00a0metres with a cane."
    assert validate_assessed_fact_source_quotes(
        [_fact(quote)], {"case_history": source}
    ) == []


@pytest.mark.parametrize(("source", "fabricated_quote"), [
    ("He independently walks 60–80 metres.", "He walks 60–80 metres under supervision."),
    ("Apixaban 5 mg twice daily.", "Apixaban 2.5 mg twice daily."),
    ("No current seizure.", "Current seizure."),
    ("Right shoulder flexion 55 degrees.", "Left shoulder flexion 55 degrees."),
    ("HbA1c 7.4%.", "HbA1c 7,4%."),
    ("Чап қўл кучи 5/5.", "Left arm strength 5/5."),
])
def test_rewritten_claims_cannot_be_presented_as_verbatim_source(source, fabricated_quote):
    issues = validate_assessed_fact_source_quotes(
        [_fact(fabricated_quote)], {"case_history": source}
    )
    assert issues == [{
        "path": "facts[0].source_quote",
        "code": "SOURCE_QUOTE_MISMATCH",
        "source_id": "case_history",
    }]


def test_a_quote_from_another_record_cannot_borrow_its_source_id():
    quote = "Apixaban 5 mg twice daily."
    assert validate_assessed_fact_source_quotes(
        [_fact(quote, source_id="case_history")],
        {"case_history": "No medication history supplied.", "document:9": quote},
    )[0]["code"] == "SOURCE_QUOTE_MISMATCH"


def test_substring_of_a_word_is_not_a_supporting_quote():
    assert validate_assessed_fact_source_quotes(
        [_fact("stable")], {"case_history": "Patient is unstable."}
    )[0]["code"] == "SOURCE_QUOTE_MISMATCH"


def test_new_fact_without_quote_is_rejected_by_schema_and_source_guard():
    fact = _fact("Right knee flexion 70 degrees.")
    fact.pop("source_quote")
    validator = Draft202012Validator(
        PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["facts"]["items"]
    )
    assert any(error.validator == "required" for error in validator.iter_errors(fact))
    assert validate_assessed_fact_source_quotes(
        [fact], {"case_history": fact["value"]}
    )[0]["code"] == "SOURCE_QUOTE_MISSING"


@pytest.mark.parametrize("quote", ["", " \n\t ", None])
def test_blank_or_nontext_quote_cannot_support_an_unknown_or_negated_fact(quote):
    fact = _fact("Allergy status not stated.")
    fact.update(source_quote=quote, presence="unknown", certainty="unknown")
    assert validate_assessed_fact_source_quotes(
        [fact], {"case_history": "Stable chronic impairment."}
    )[0]["code"] == "SOURCE_QUOTE_MISSING"


def test_unknown_source_and_error_payload_do_not_leak_patient_text():
    sensitive = "Example Patient has a private clinical finding."
    issues = validate_assessed_fact_source_quotes(
        [_fact(sensitive, source_id=sensitive)], {"case_history": sensitive}
    )
    assert issues[0]["code"] == "SOURCE_QUOTE_UNKNOWN_SOURCE"
    assert sensitive not in json.dumps(issues)
    assert issues[0]["source_id"] == ""
    assert set(issues[0]) == {"path", "code", "source_id"}


def test_malformed_source_id_cannot_crash_error_reporting():
    fact = _fact("A quoted observation.")
    fact["source_id"] = ["case_history"]
    assert validate_assessed_fact_source_quotes(
        [fact], {"case_history": "A quoted observation."}
    )[0]["code"] == "SOURCE_QUOTE_UNKNOWN_SOURCE"


def test_empty_new_extraction_does_not_revalidate_existing_accepted_records():
    assert validate_assessed_fact_source_quotes([], {"case_history": ""}) == []


def test_quote_membership_does_not_claim_to_prove_summary_entailment():
    quote = "He independently walks 60–80 metres indoors."
    fact = _fact(quote)
    fact["value"] = "He requires supervision for all indoor walking."
    original = copy.deepcopy(fact)
    # Literal membership is the deterministic boundary. The original quote
    # must remain available to the independent semantic verifier; this guard
    # must not silently replace it or pretend it adjudicated the paraphrase.
    assert validate_assessed_fact_source_quotes(
        [fact], {"case_history": quote}
    ) == []
    assert fact == original
