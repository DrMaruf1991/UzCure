"""A safety concern sent to the doctor carries its words (T4).

Staging tka 8b29f360: result.__meta.artifact.safety_review.concerns[1] =
{rule_id: "current_orthostatic_dizziness", state: PRESENT, concern: "", supporting_evidence:
[one verified quotation]}, and review.decision_queue[0].details.concerns[1] the same: an acute
concern that blocks activation with no words, beside concerns[0] whose words are present.

Where the words are lost (application/clinical_hold.project_clinical_hold_details): the
concern's words are ASSESS's hold_details.patient_specific_concern, an explanation that must
carry its own exact source quotation. The contract let it be null ("if the supplied material
does not establish an item, return null"), and a non-verbatim quotation withheld the WORDS
with it (`explanation()` returns None), while the finding itself, with its separately verified
supporting_evidence, still became a concern (safety_review.build_safety_review: concern = "").
Which of the two happened on tka is not recoverable offline (the stored ASSESS answer is
encrypted on staging); both are closed here.

Fix: the ASSESS contract states patient_specific_concern for every hold_details (never null);
its words are kept when only their own quotation fails (`concern_citation: "unverified"`, the
finding's verified supporting_evidence stays its grounding); a concern that still has no words
is named on the record (integrity code CONCERN_WITHOUT_WORDS), never silent.
"""

from __future__ import annotations

from app.features.plan_generation.application.clinical_hold import project_clinical_hold_details
from app.features.plan_generation.application.safety_review import build_safety_review

CASE = (
    "Post-op day 2: an episode of orthostatic dizziness with blood pressure falling to 98/60, "
    "no loss of consciousness. Wound edges mildly red, no discharge."
)
QUOTE = "an episode of orthostatic dizziness with blood pressure falling to 98/60"


def _finding(concern):
    return {
        "rule_id": "current_orthostatic_dizziness",
        "state": "PRESENT",
        "currency": "CURRENT_UNRESOLVED",
        "source_ids": ["case_history"],
        "missing_information": ["Whether dizziness recurs during supervised mobilization"],
        "hold_details": None if concern is None else {
            "patient_specific_concern": concern,
            "supporting_evidence": [{"source_id": "case_history", "source_quote": QUOTE}],
            "urgency": None,
            "required_action": None,
            "reassessment_criteria": [],
        },
    }


def _review(finding):
    assessment = {"acute_findings": [finding], "current_acute_status": "CURRENT_UNRESOLVED",
                  "proposed_disposition": "PROCEED", "disposition_reason": "Current orthostatic dizziness."}
    details = project_clinical_hold_details(assessment, source_texts={"case_history": CASE}, policy_text="")
    return build_safety_review(assessment=assessment, gate_disposition="HOLD", hold_details=details)


def test_the_concern_keeps_its_words_when_only_its_own_quotation_is_not_verbatim():
    review = _review(_finding({
        "text": "Current orthostatic dizziness with a blood-pressure drop on mobilization.",
        "source_id": "case_history",
        "source_quote": "orthostatic dizziness, BP 98/60",  # paraphrased, not in the case
    }))
    [concern] = review["concerns"]
    assert concern["concern"] == "Current orthostatic dizziness with a blood-pressure drop on mobilization."
    assert concern["concern_citation"] == "unverified"
    assert [e["source_quote"] for e in concern["supporting_evidence"]] == [QUOTE]  # its grounding
    assert "CONCERN_WITHOUT_WORDS" not in review["integrity_codes"]


def test_a_verified_concern_says_so():
    review = _review(_finding({"text": "Current orthostatic dizziness.", "source_id": "case_history",
                               "source_quote": QUOTE}))
    [concern] = review["concerns"]
    assert (concern["concern"], concern["concern_citation"]) == ("Current orthostatic dizziness.", "verified")


def test_a_concern_with_no_words_is_named_on_the_record_never_silent():
    review = _review(_finding(None))
    [concern] = review["concerns"]
    assert concern["concern"] == ""
    assert "CONCERN_WITHOUT_WORDS" in review["integrity_codes"]


def test_the_assess_contract_never_lets_the_concern_be_null():
    from app.features.plan_generation.application.llm_functions import (
        ASSESS_PATIENT_CONTEXT_PROMPT,
        PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
    )

    finding = PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["acute_findings"]["items"]
    details = next(option for option in finding["properties"]["hold_details"]["anyOf"] if option.get("type") == "object")
    concern = details["properties"]["patient_specific_concern"]
    assert "anyOf" not in concern and concern.get("type") == "object", concern
    assert "patient_specific_concern is never null" in ASSESS_PATIENT_CONTEXT_PROMPT
