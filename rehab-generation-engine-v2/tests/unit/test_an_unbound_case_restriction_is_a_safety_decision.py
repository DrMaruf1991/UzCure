"""A case-wide restriction the patient's exercise cards do not carry is ONE safety decision.

CON (E4, edc1383): Call 1 names each restriction the record gives for all of the
patient's activity (hip 092c21f0 fact-04, the surgeon's precautions); the author
must carry it in one alert marked binds_every_exercise, which the patient card
appends to every exercise. When no delivered alert carries it the engine emits
CASE_RESTRICTION_NOT_BOUND, whose detail tells the doctor to "add them before
approval". Measured on the release after the merge (5b8b8f9): the gate classified
it `record`, needs_decision False - the plan approved with the patient's cards
silent on a restriction the case names. That is a patient-safety risk named in
the case, the one thing the minimum safety layer blocks on (domain/review_gate).
"""
from app.features.plan_generation.application.case_restrictions import CASE_RESTRICTION_NOT_BOUND
from app.features.plan_generation.domain.review_gate import (
    SAFETY_DECISION,
    classify_finding,
    needs_decision,
)


def _row(path="fact-04"):
    return {"code": CASE_RESTRICTION_NOT_BOUND.upper(), "outcome": "DOCTOR_ATTENTION", "claim_path": path}


def test_an_unbound_case_restriction_needs_the_doctors_decision():
    row = _row()
    assert classify_finding(row["code"], row["outcome"], row["claim_path"]) == SAFETY_DECISION
    assert needs_decision(row, {}) is True


def test_it_is_a_decision_whatever_its_path_addresses():
    for path in ("fact-04", "safety_alerts.0", ""):
        assert classify_finding(CASE_RESTRICTION_NOT_BOUND, "DOCTOR_ATTENTION", path) == SAFETY_DECISION


def test_an_acute_review_does_not_absorb_it():
    """The acute activation review decides the case-safety concern only; a restriction
    missing from the patient's cards is a separate concern the doctor decides once."""
    result = {"__meta": {"artifact": {"safety_review": {"state": "ACUTE_ACTIVATION_REVIEW"}}}}
    assert needs_decision(_row(), result) is True
