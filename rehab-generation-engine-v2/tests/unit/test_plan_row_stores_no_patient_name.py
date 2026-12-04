"""E5-1: the approved plan row never stores the patient's name in plaintext.

`rehab_plans.ai_raw_response` is a plain JSON column. The job result carries `plan_metadata.patient_name`
(bound from the encrypted users row for the doctor's job screen, stored encrypted on the job). Every write
of the plan row goes through `_without_artifact`, which now blanks the name and keeps the identity.
"""
from app.features.plan_generation.infrastructure.plan_writer import _without_artifact
from app.features.plan_generation.jobs.recovery import _canonical

RESULT = {
    "plan_metadata": {"patient_id": "42", "patient_name": "Test Person Name", "diagnosis_short": "x"},
    "phases": [{"phase_number": 1}],
    "__meta": {"artifact": {"signed": True}, "model": "m"},
}


def test_the_plan_row_payload_has_no_patient_name_and_keeps_the_identity():
    row = _without_artifact(RESULT)
    assert row["plan_metadata"]["patient_name"] == ""
    assert row["plan_metadata"]["patient_id"] == "42"
    assert "artifact" not in row["__meta"]
    assert RESULT["plan_metadata"]["patient_name"] == "Test Person Name"  # the job result is not mutated


def test_recovery_still_matches_a_row_written_before_the_change():
    old_row = {k: v for k, v in RESULT.items() if k != "__meta"} | {"__meta": {"model": "m"}}
    assert _canonical(old_row) == _canonical(RESULT)
