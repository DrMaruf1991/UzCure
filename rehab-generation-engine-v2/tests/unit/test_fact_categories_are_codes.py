"""A case fact's category is a code from one published record taxonomy.

Before: layer 1 named each fact's category in free text, and three readers
guessed from the words. The case budget counted medications by the prefix
"medication", the privacy quarantine dropped a fact only when its free text
equalled a quarantined field's name, and the review screen grouped facts by an
English keyword table, so every Russian or Uzbek category read "Other".

Now the category is one of the International Patient Summary section codes
(fact_categories.py), the privacy key is the fact's own classified sub-field,
and an identifier fact is always withheld.
"""
from __future__ import annotations

import json

import pytest

from app.features.plan_generation.application.candidate_budget import CaseSignal
from app.features.plan_generation.application.llm_functions import _ASSESSED_FACT
from app.features.plan_generation.domain.fact_categories import (
    FACT_CATEGORIES,
    FACT_CATEGORY_SECTIONS,
    IDENTIFIER_CATEGORY,
)
from app.features.plan_generation.policy.bundle import PolicyBundleError, bundle_from_payload
from tests.bench import candidate_hooks as h
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.unit.test_codex_candidate_findings_wave2_2026_09_05 import run
from tests.never_fail_support import no_authored_content

# HL7 FHIR IPS STU2 section names, as published
# (hl7.org/fhir/uv/ips/STU2/Structure-of-the-International-Patient-Summary.html),
# plus the document header that carries the patient.
IPS_SECTIONS = {
    "Problem List", "Allergies and Intolerances", "Medication Summary", "Immunizations",
    "Diagnostic Results", "History of Procedures", "Medical Devices", "Advance Directives",
    "Alerts", "Functional Status", "History of Past Problems", "History of Pregnancy",
    "Patient Story", "Plan of Care", "Social History", "Vital Signs", "Patient (header)",
}


def test_every_code_realizes_a_published_ips_section_and_every_section_has_a_code():
    realized = {section for section, _ in FACT_CATEGORY_SECTIONS.values()}
    assert realized <= IPS_SECTIONS
    assert realized == IPS_SECTIONS, sorted(IPS_SECTIONS - realized)


def test_the_schema_admits_only_the_codes_and_names_each_one():
    category = _ASSESSED_FACT["properties"]["category"]
    assert category["enum"] == list(FACT_CATEGORIES)
    for code in FACT_CATEGORIES:
        assert code in category["description"]
    assert "field" in _ASSESSED_FACT["required"]


def _signal(facts):
    return CaseSignal.from_assessment({"facts": facts}, case_words=100)


def test_the_budget_counts_codes_not_word_prefixes():
    signal = _signal(
        [{"category": "medication"}, {"category": "medication"}, {"category": "comorbidity"}, {"category": "alert"}]
    )
    assert (signal.medication_count, signal.comorbidity_count, signal.contraindication_count) == (2, 1, 1)
    # The old free words are not codes and are not counted by accident.
    legacy = _signal([{"category": "medications"}, {"category": "comorbidities"}, {"category": "contraindication"}])
    assert (legacy.medication_count, legacy.comorbidity_count, legacy.contraindication_count) == (0, 0, 0)


def test_an_identifier_fact_is_withheld_even_when_no_field_was_quarantined():
    def assessment(req, value):
        value = h.assess(req, value)
        value["facts"].append({**value["facts"][0], "category": IDENTIFIER_CATEGORY, "field": "diagnosis", "value": "Ahmedova Dilnoza"})
        return value

    outcome, provider = run(assess=assessment)
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings[:3])
    assert outcome.privacy_quarantined == [IDENTIFIER_CATEGORY]
    downstream = [r for r in provider.requests if r.generation_stage != "assess_patient_context"]
    assert downstream
    for req in downstream:
        sent = (req.user_message or "") + json.dumps(req.system or [], ensure_ascii=False)
        assert "Ahmedova Dilnoza" not in sent
    assert all(fact.get("category") != IDENTIFIER_CATEGORY for fact in outcome.case_facts)


def test_a_case_with_no_identifier_and_no_quarantine_is_untouched():
    outcome, _ = run(assess=h.assess)
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings[:3])
    assert outcome.privacy_quarantined == []
    assert [fact["category"] for fact in outcome.case_facts] == ["source_excerpt"]
    assert [fact["annotation_authority"] for fact in outcome.case_facts] == ["unverified"]
    assert [fact["assessment_annotations"]["category"] for fact in outcome.case_facts] == ["index_condition"]
    assert all(fact["source_quote"] for fact in outcome.case_facts)


def test_a_free_text_category_is_refused_by_the_contract():
    def assessment(req, value):
        value = h.assess(req, value)
        value["facts"][0]["category"] = "diagnosis"
        return value

    outcome, provider = run(assess=assessment)
    # NEVER-FAIL d4 (B2B): the contract still refuses the free-text category -
    # that fact is not admitted - and the rest of the case is planned.
    assert any(f.get("kind") == "invalid_facts_withheld" for f in outcome.findings)
    assert all(f.get("category") != "diagnosis" for f in outcome.case_facts)
    assert len(provider.requests) >= 1


def test_a_required_patient_fact_must_be_a_code():
    payload = {**BENCH_POLICY_PAYLOAD, "required_patient_facts": ["diagnosis"]}
    with pytest.raises(PolicyBundleError, match="not fact category codes"):
        bundle_from_payload(payload)
    ok = bundle_from_payload({**BENCH_POLICY_PAYLOAD, "required_patient_facts": ["index_condition"]})
    assert ok.required_patient_facts == ("index_condition",)
