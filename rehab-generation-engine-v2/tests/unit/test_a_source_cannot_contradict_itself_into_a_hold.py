"""One record that disagrees with itself is not two claims about the patient.

REPRODUCED ON THE DEPLOYED SYSTEM. Staging build 69a1014, 2026-09-07, the
four-language benchmark: English and Uzbek generated complete plans for patient
1; Russian (job c6c7c300) and Uzbek Cyrillic (job d388040e) held at layer 1 on
the SAME patient and the SAME case, and this is what they held on:

    FACT_CONTRADICTION | subject: laterality
      rule: contradiction_policy:laterality
      "Two prior_plan_versions records name opposite sides of the
       stroke/hemiparesis: right and left. This is a HISTORICAL contradiction,
       unrelated to the side of the arthroplastied knee."
      — sources patient360:context:prior_plan_versions
        and patient360:context:prior_plan_versions disagree; policy: HOLD

BOTH SIDES ARE THE SAME SOURCE ID. Two archived plan versions in one record
disagree with each other about a condition that is not the one being
rehabilitated — and the model says so in the finding itself — and the run was
graded exactly as though the doctor had written left where the chart said right.
That is the wrong-side risk `laterality: HOLD` exists for, and this is not it.

The engine already had the shape in front of it: `evaluate_contradictions`
carries a comment about `"sources case_history and case_history disagree"`
telling a doctor nothing to reconcile (staging job 808ea356, 2026-09-05). The
message was improved; the disposition was not.

A contradiction between two claims from ONE source is an internal inconsistency
in that record: disclosed to the doctor, never a current safety stop. Nothing
here reads clinical content — it compares two source ids.
"""

from __future__ import annotations

from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.features.plan_generation.policy.engine import (
    contradiction_disposition,
    evaluate_contradictions,
)

BASE = {
    "policy_version": "test/1",
    "effective_date": "2026-09-07",
    "approved_by": "test",
    "schema_version": "rehab-policy-bundle/1.0.0",
}
STRICT = bundle_from_payload({**BASE, "contradiction_policy": {"laterality": "HOLD", "default": "HOLD"}})

PRIOR = "patient360:context:prior_plan_versions"
SELF_CONFLICT = [{"kind": "laterality", "first_source_id": PRIOR, "second_source_id": PRIOR}]
REAL_CONFLICT = [
    {"kind": "laterality", "first_source_id": "case_history", "second_source_id": PRIOR}
]


def test_a_record_disagreeing_with_itself_does_not_hold():
    """THE REPRODUCTION: jobs c6c7c300 and d388040e, in one assertion."""
    assert contradiction_disposition(STRICT, SELF_CONFLICT) == "PROCEED"


def test_a_real_left_right_conflict_still_holds():
    """The wrong-side risk this policy exists for is untouched: two DIFFERENT
    sources disagreeing about a side still stops the generation."""
    assert contradiction_disposition(STRICT, REAL_CONFLICT) == "HOLD"


def test_the_internal_inconsistency_is_still_reported_to_the_doctor():
    """Not holding is not silence. The doctor still reads that one record
    disagrees with itself, and that it was disclosed rather than graded."""
    findings = evaluate_contradictions(STRICT, SELF_CONFLICT)
    assert len(findings) == 1
    assert findings[0].rule_kind == "FACT_INTERNALLY_INCONSISTENT_SOURCE"
    assert PRIOR in findings[0].detail
    assert findings[0].policy_rule_id == "internal_source_inconsistency"


def test_it_holds_for_every_kind_not_just_laterality():
    """The class, not the one subject the benchmark happened to hit."""
    for kind in ("laterality", "diagnosis", "medication", "medication_dose_conflict"):
        rows = [{"kind": kind, "first_source_id": PRIOR, "second_source_id": PRIOR}]
        assert contradiction_disposition(STRICT, rows) == "PROCEED", kind


def test_an_unnamed_source_on_one_side_is_not_treated_as_a_self_conflict():
    """`?` is what the engine writes when a side is missing. Two missing sides
    are not evidence that one record disagreed with itself, so the strict
    grading stands."""
    rows = [{"kind": "laterality"}]
    assert contradiction_disposition(STRICT, rows) == "HOLD"


def test_the_clinician_addendum_still_supersedes():
    rows = [{"kind": "laterality", "first_source_id": "clinical_context_update",
             "second_source_id": "case_history"}]
    assert contradiction_disposition(STRICT, rows) == "PROCEED"
    assert evaluate_contradictions(STRICT, rows)[0].rule_kind == "FACT_SUPERSEDED_BY_CLINICIAN"
