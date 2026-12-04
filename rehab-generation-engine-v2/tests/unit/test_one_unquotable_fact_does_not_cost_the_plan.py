"""A fact that cannot be quoted is dropped. The rehabilitation is not.

THE SAME DEATH TWICE, ACROSS A FIX:

    61fdb3ae  uz-cyrl  build c96fa36  2026-09-06
    b4332387  uz-cyrl  build ebde4bb  2026-09-07
    both: CANDIDATE_TECHNICAL_FAILURE:missing_required_fields

Both ran `assess_patient_context` twice (`stage_usage.calls = 2`), which happens
only on the quote-recovery path, so both died at the same line after the one
bounded recovery had been spent: any fact still failing the verbatim-quote check
returned MISSING_REQUIRED_FIELDS, a TECHNICAL_FAILURE. A 758-word stroke case
produced no plan and no clinical reason because ONE of about thirty extracted
facts quoted the doctor's own text with a character the normaliser does not
fold.

The typography fix of `1ca3a3a` made it rarer without removing the class. A
defect that returns after a fix is proof the root was not fixed: the root is
that a formatting failure on one fact was fatal to the whole generation.

These tests hold the replacement in both directions — the unquotable fact does
not survive, and the plan does.
"""

from __future__ import annotations

from tests.pipeline_source import pipeline_source

SOURCE = pipeline_source()


def _quote_region() -> str:
    """The branch that runs AFTER the one bounded recovery — the one that used
    to end the generation. Anchored on its own comment, not on an ordinal."""
    start = SOURCE.index("            # A FACT THAT CANNOT BE QUOTED IS DROPPED. THE PLAN IS NOT.")
    return SOURCE[start : start + 3600]


def test_the_unquotable_fact_leaves_the_assessment():
    region = _quote_region()
    assert '"facts": [' in region
    assert "index not in unverifiable" in region


def test_the_run_no_longer_stops_on_the_first_unquotable_fact():
    """The stop is still reachable — it guards the case where nothing could be
    identified to drop — but it is no longer the answer to a fact that CAN be
    dropped."""
    region = _quote_region()
    dropped_at = region.index("quote_issues = []")
    stop_at = region.index("fp.FailureKind.MISSING_REQUIRED_FIELDS")
    assert dropped_at < stop_at, "the drop must be attempted before the stop"


def test_the_doctor_is_told_which_observation_was_not_used():
    region = _quote_region()
    assert "unverifiable_facts_withheld" in region
    # The finding names each fact as its subject; the line once appended to
    # disclosed_absences here was overwritten unread (ledger C1-5,
    # test_no_disclosure_is_written_to_be_overwritten.py).
    assert '"subjects": subjects_for(' in region


def test_the_finding_still_records_every_invalid_quote():
    region = _quote_region()
    assert '"kind": "fact_source_quote_invalid"' in region


def test_nothing_here_decides_clinical_safety():
    """Dropping a fact is an admission decision. What remains is graded by the
    policy engine, which is where a missing safety-critical fact becomes a
    clinical HOLD that names it."""
    region = _quote_region()
    for word in ("stroke", "seizure", "bleed", "mmHg", "anticoagul"):
        assert word.lower() not in region.lower(), word


def test_no_provider_call_is_bought_to_correct_a_quotation():
    """THE FOURTH SEMANTIC CALL IS GONE, not merely bounded.

    This asserted the allowance guard that kept `source_quote_recovery` to one
    dispatch. A slipped quotation is now realigned to its own source span by
    `align_source_quote`, which is string work, and one that cannot be aligned
    is dropped and disclosed exactly as before."""
    assert "_recover_assessment_quotes" not in SOURCE
    assert "align_assessment_quotes" in SOURCE


def test_the_contract_hash_covers_only_prompts_the_pipeline_sends():
    """An edit to a prompt nothing sends must not fail every in-flight job as
    CONTRACT_CHANGED: the recovery prompt outlived its call (review M8)."""
    import inspect
    import re

    from app.features.plan_generation.application import llm_functions
    from app.features.plan_generation.application import assessment_source_contract
    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        candidate_contract_hash,
    )

    hashed = set(re.findall(r'"([A-Z_]+)"', inspect.getsource(candidate_contract_hash)))
    assert hashed - {"CONTRACT_VERSION"}, "the hash names no contract"
    for name in hashed - {"CONTRACT_VERSION"}:
        # Assessment schemas now pass through the source-binding builder.
        actual_callers = SOURCE + inspect.getsource(assessment_source_contract)
        assert re.search(rf"\b{name}\b", actual_callers), f"{name} is hashed but never sent"
    assert not hasattr(llm_functions, "SOURCE_QUOTE_RECOVERY_PROMPT")
    assert not hasattr(llm_functions, "SOURCE_QUOTE_RECOVERY_SCHEMA")
