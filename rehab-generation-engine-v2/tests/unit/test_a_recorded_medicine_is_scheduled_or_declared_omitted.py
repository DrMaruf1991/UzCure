"""A current medicine recorded in the case is scheduled or declared omitted, or
the doctor is told.

LEDGER PL-5 / OM-77: paracetamol, named in the ru and uz staging cases
(84b2265e, 121cdb3c), was missing from the medication schedule with no omission
declared, and no gate required either. Checked by identity only: a current,
present medication fact is addressed when the verifier or an author statement
binds it to a DELIVERED medication_schedule row, or when an omission names it in
omitted_sections.fact_ids (MED-2, staging 100cedf4 / 092c21f0). Otherwise
MEDICATION_NOT_ADDRESSED (DOCTOR_ATTENTION, four languages) names the fact. No
drug name is compared or added; the plan is still generated.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.review_localization import finding_detail
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def assess(req, value):
    value = candidate_hooks.assess(req, value)
    # The fixture fact keeps the case sentence it was copied from as its quote (a quote
    # must be a verbatim substring of the case, or the fact is withheld); a finding then
    # names it by that sentence, never by the assessor's value (cycle 3, F-1).
    medicine = dict(value["facts"][0], category="medication", field="medication", value="a recorded current medicine")
    value["facts"].append(medicine)
    return value


def _missing(outcome):
    return [f for f in outcome.findings if f.get("kind") == "medication_not_addressed"]


def test_an_unscheduled_undeclared_medicine_is_named_and_the_plan_is_still_delivered():
    outcome, _ = run({**candidate_hooks.HOOKS, "assess_patient_context": assess})
    assert outcome.artifact is not None
    found = _missing(outcome)
    assert found and found[0]["paths"] == ["fact-02"]
    assert found[0]["subjects"]["fact-02"] == {"text": str(found[0]["subjects"]["fact-02"]["text"]), "source": "case"}
    assert found[0]["subjects"]["fact-02"]["text"] != "a recorded current medicine", "the assessor's value is never presented as the case's words"
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert finding_detail(found[0], language)


def test_a_medicine_traced_to_a_schedule_row_raises_nothing():
    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["statements"].append({
            "claim_path": "medication_schedule.0", "text": "scheduled as recorded",
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "fact-02"},
            "support_state": "SUPPORTED",
        })
        return value

    outcome, _ = run({**candidate_hooks.HOOKS, "assess_patient_context": assess,
                      "author_grounded_rehabilitation_plan": author})
    assert not _missing(outcome)


def test_a_declared_omission_addresses_the_facts_it_names_and_only_those():
    """REWRITTEN (MED-2). This test asserted that an omission naming `medication_schedule` raises
    nothing, which pinned the defect: one omission silenced the check for EVERY current medicine
    (staging hip 092c21f0 declared one planned medicine omitted, so no medicine was ever checked).
    An omission now addresses exactly the facts it lists in `fact_ids`."""
    def author_with(fact_ids):
        def author(req, value):
            value = candidate_hooks.author(req, value)
            value["plan"]["omitted_sections"] = [{"section": "medicines", "reason": "managed elsewhere",
                                                 "section_keys": ["medication_schedule"],
                                                 "fact_ids": fact_ids}]
            return value
        return author

    named, _ = run({**candidate_hooks.HOOKS, "assess_patient_context": assess,
                    "author_grounded_rehabilitation_plan": author_with(["fact-02"])})
    assert not _missing(named)
    unnamed, _ = run({**candidate_hooks.HOOKS, "assess_patient_context": assess,
                      "author_grounded_rehabilitation_plan": author_with([])})
    assert [f["paths"] for f in _missing(unnamed)] == [["fact-02"]]
