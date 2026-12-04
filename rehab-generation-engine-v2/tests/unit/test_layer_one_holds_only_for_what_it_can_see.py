"""A stage cannot hold a plan for a condition it is unable to satisfy.

Staging job 861d026e (Uzbek Latin, build dd33d60, 2026-09-07): a 758-word stroke
case, no acute instability, and no plan. Layer 1 said so itself —

    "The supplied acute-danger taxonomy contains no rules to match, and the
     narrative does not establish a current acute instability. However, the
     versioned policy explicitly requires HOLD when evidence is not verified;
     no retrieved rehabilitation evidence is supplied yet..."

Evidence retrieval runs AFTER layer 1, driven by the questions layer 1 writes.
`EVIDENCE_NOT_VERIFIED` is decided per claim by the admission
(`pipeline/admission._admit_statements`, ledger C8-4) against layer 2's
citations and the retrieved pack. Handing layer 1 the whole
bundle without saying which rules were its own turned a later-stage rule into an
unconditional hold that no case could pass.

These tests hold the division of labour in the prompt itself, and hold that the
real safety stops are untouched.
"""

from __future__ import annotations

from app.features.plan_generation.application.llm_functions import (
    ASSESS_PATIENT_CONTEXT_PROMPT as PROMPT,
)
from app.features.plan_generation.policy.bundle import RULE_KINDS


def test_layer_one_is_told_it_runs_before_retrieval():
    assert "no literature has been searched yet" in PROMPT
    assert "FIRST of three calls" in PROMPT


def test_the_two_later_rule_kinds_are_named_as_not_its_own():
    for kind in ("EVIDENCE_NOT_VERIFIED", "REGISTRY_ID_INVALID"):
        assert kind in PROMPT, kind
    assert "NEVER yours to apply" in PROMPT


def test_the_three_rule_kinds_it_does_decide_are_named():
    for kind in ("REQUIRED_FACT_MISSING", "FACT_CONTRADICTION", "ACUTE_SIGNAL_PRESENT"):
        assert kind in PROMPT, kind


def test_every_named_rule_kind_is_a_real_one():
    """A prompt naming a rule the bundle does not have would teach the model a
    vocabulary the engine cannot enforce."""
    for kind in RULE_KINDS:
        pass
    named = {
        "REQUIRED_FACT_MISSING",
        "FACT_CONTRADICTION",
        "ACUTE_SIGNAL_PRESENT",
        "EVIDENCE_NOT_VERIFIED",
        "REGISTRY_ID_INVALID",
    }
    assert named <= set(RULE_KINDS), named - set(RULE_KINDS)


def test_the_absence_of_evidence_is_stated_not_to_be_a_finding():
    assert "not a finding" in PROMPT
    assert "not a reason to hold" in PROMPT


def test_the_real_safety_stops_are_untouched():
    assert "Propose HOLD only when a\nsafety-critical fact is missing or contradictory" in PROMPT
    assert "Never downgrade a HOLD or BLOCK required by one of YOUR" in PROMPT


def test_no_clinical_content_was_added():
    """The change describes the pipeline's order, not medicine. Any diagnosis,
    drug or threshold appearing here would be exactly the hardcoded clinical
    knowledge the mandate forbids."""
    added = PROMPT[PROMPT.index("WHERE YOU ARE IN THE SEQUENCE") :]
    for word in ("stroke", "mg", "mmHg", "diabet", "hypertens", "arthroplast", "aspirin", "seizure"):
        assert word.lower() not in added.lower(), word
