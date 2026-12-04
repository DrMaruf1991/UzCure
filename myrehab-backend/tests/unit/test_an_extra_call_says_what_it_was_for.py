"""A run that bought a recovery call records what it recovered from.

Staging jobs 3a3808e0 (uz) and 80bcda3f (uz-cyrl), build 1ca3a3a, 2026-09-06:
six physical provider calls each, `routing` naming the sixth
`source_quote_recovery`, and nothing in the delivered artifact saying why. The
reasons were in `outcome.findings`, which the payload carries only when a run is
HELD — so exactly the runs that succeed, and are therefore never investigated,
were the ones that dropped the record of what they had to work around.

The reason CODE matters as much as the kind. `source_quote_recovery` fires on
most runs and costs a physical call; knowing it was SOURCE_QUOTE_MISMATCH rather
than SOURCE_QUOTE_UNKNOWN_SOURCE is what says whether layer 1 quoted badly or
cited a source it was never given.
"""

from __future__ import annotations

from app.features.plan_generation.application.candidate_runner import candidate_safety_meta
from tests.unit.outcome_double import outcome_double, three_layer_calls


def _with(findings):
    return outcome_double(three_layer_calls(), findings=list(findings))


def test_the_recovery_that_cost_a_call_is_named():
    meta = candidate_safety_meta(
        _with(
            [
                {"kind": "fact_source_quote_invalid", "path": "facts[2]", "code": "MISMATCH"},
                {"kind": "fact_source_quote_recovered", "path": "facts[2]"},
            ]
        )
    )
    assert meta["finding_kinds"] == {
        # The CODE is half the answer: a mismatch means layer 1 quoted badly, an
        # unknown source means it cited something it was never given.
        "fact_source_quote_invalid:MISMATCH": 1,
        "fact_source_quote_recovered": 1,
    }


def test_repeated_kinds_are_counted_not_listed_twice():
    meta = candidate_safety_meta(_with([{"kind": "unrepaired_claims_withheld"} for _ in range(3)]))
    assert meta["finding_kinds"] == {"unrepaired_claims_withheld": 3}


def test_a_clean_run_says_so_rather_than_saying_nothing():
    assert candidate_safety_meta(_with([]))["finding_kinds"] == {}


def test_the_detail_of_a_finding_never_travels_with_the_kinds():
    meta = candidate_safety_meta(
        _with(
            [
                {
                    "kind": "fact_source_quote_invalid",
                    "detail": "Bemor oʻng tizza artroplastikasidan keyin",
                }
            ]
        )
    )
    assert "Bemor" not in str(meta["finding_kinds"])


def test_a_finding_that_uses_the_policy_vocabulary_is_still_named():
    meta = candidate_safety_meta(_with([{"rule_kind": "PRIVACY_FIELD_QUARANTINED"}]))
    assert meta["finding_kinds"] == {"PRIVACY_FIELD_QUARANTINED": 1}
