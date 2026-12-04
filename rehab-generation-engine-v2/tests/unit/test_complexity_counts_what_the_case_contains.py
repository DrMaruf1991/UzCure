"""LM-3 / C3-6: the complexity signal counts what the case contains, once.

LM-3: facts the first call read as negated, and the same fact extracted twice,
were counted (p141: six negated alerts gave the "contraindications" driver).
C3-6: the acute count read certainty and ignored currency, so UNCERTAIN +
NEGATED counted and PRESENT + CURRENT_UNRESOLVED did not (140ceb02).
"""
from app.features.plan_generation.application.candidate_budget import CaseSignal


def _fact(category, value, presence="present"):
    return {"category": category, "field": category, "value": value, "presence": presence,
            "temporality": "current"}


def test_negated_facts_are_not_contained():
    signal = CaseSignal.from_assessment(
        {"facts": [_fact("alert", f"no sign {i}", "negated") for i in range(6)]}, case_words=300
    )
    assert signal.contraindication_count == 0
    assert "contraindications" not in signal.complexity_drivers


def test_the_same_fact_twice_is_one_fact():
    facts = [_fact("medication", "Apixaban 5 mg"), _fact("medication", " apixaban  5 MG ")]
    assert CaseSignal.from_assessment({"facts": facts}, case_words=300).medication_count == 1


def test_a_negated_uncertain_finding_is_not_unresolved():
    acute = [{"rule_id": "x", "state": "UNCERTAIN", "currency": "NEGATED"},
             {"rule_id": "y", "state": "UNCERTAIN", "currency": "RESOLVED_OR_HISTORICAL"}]
    signal = CaseSignal.from_assessment({"acute_findings": acute}, case_words=300)
    assert signal.unresolved_acute_count == 0
    assert "acute_uncertainty" not in signal.complexity_drivers


def test_a_present_current_finding_is_unresolved():
    acute = [{"rule_id": "x", "state": "PRESENT", "currency": "CURRENT_UNRESOLVED"}]
    assert CaseSignal.from_assessment({"acute_findings": acute}, case_words=300).unresolved_acute_count == 1
