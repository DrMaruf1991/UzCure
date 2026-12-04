"""Two accounts of one run, disagreeing again, inside the fix meant to stop it.

Production job a3136223 (English, build 46b2469, 2026-09-07), read back from the
deployed API after the fix that put aborted attempts on the record:

    aborted_attempts:  1
    call_budget:       expected 4, actual 4, unexplained 0
    segment_seconds:   unattributed 122.647
    llm:aborted key:   absent

The call budget explained the extra dispatch and the timeline still could not
say where 122.6 seconds of a 495-second run went. The cause is ordering: the
timeline is finalised inside `run()`, and the spend ledger — the only place an
aborted dispatch is recorded — is read in the `finally` block that follows. The
loop attributing aborted seconds therefore ran before there was anything to
attribute, and wrote nothing.

The arithmetic is a pure function so it can be asserted without a provider. It
has to be: the offline bench has no call recorder, so it cannot produce a ledger
entry, and two attempts to reproduce this on the bench failed for that reason.
"""

from __future__ import annotations

from app.features.plan_generation.application.candidate_pipeline import (
    attribute_aborted_seconds,
)

# The exact timeline production reported for job a3136223.
LIVE = {
    "evidence_retrieval": 11.3,
    "registry_retrieval": 0.2,
    "deterministic_kernel": 0.002,
    "llm:assess_patient_context": 136.1,
    "llm:author_grounded_rehabilitation_plan": 164.2,
    "llm:verify_complete_artifact": 60.2,
    "unattributed": 122.647,
}
WALL = 494.8
ABORT = [{"stage": "assess_patient_context", "outcome": "timeout", "latency_ms": 120005}]


def test_the_aborted_dispatch_gets_its_own_line():
    out = attribute_aborted_seconds(LIVE, ABORT, WALL)
    assert out["llm:aborted:assess_patient_context"] == 120.005


def test_the_unattributed_remainder_closes():
    """122.6 s of a 495 s run was unexplained. Naming the abort leaves single
    digits, which is the ordinary cost of the deterministic work between
    layers."""
    before = LIVE["unattributed"]
    after = attribute_aborted_seconds(LIVE, ABORT, WALL)["unattributed"]
    assert before > 100
    assert after < 10, after


def test_a_run_with_no_abort_is_untouched():
    out = attribute_aborted_seconds(LIVE, [], WALL)
    assert out == LIVE
    assert not any(k.startswith("llm:aborted") for k in out)


def test_two_aborts_at_the_same_stage_are_summed_not_overwritten():
    out = attribute_aborted_seconds(
        LIVE,
        [
            {"stage": "assess_patient_context", "latency_ms": 120005},
            {"stage": "assess_patient_context", "latency_ms": 30000},
        ],
        WALL,
    )
    assert out["llm:aborted:assess_patient_context"] == 150.005


def test_the_remainder_never_goes_negative():
    out = attribute_aborted_seconds(LIVE, [{"stage": "x", "latency_ms": 900_000}], WALL)
    assert out["unattributed"] == 0.0


def test_an_empty_timeline_is_left_alone():
    """A run that stopped before the timeline was built has nothing to correct,
    and must not gain a lone aborted line with no context."""
    assert attribute_aborted_seconds({}, ABORT, WALL) == {}


def test_an_aborted_verify_leg_is_not_double_booked():
    """RC-11 fix round 2, Minor: `llm:verify_complete_artifact` is already the
    wall clock around `_verify()`'s own gather, which already spans an
    aborted leg inside a batch's own recovery loop. Adding it again under
    `llm:aborted:verify_complete_artifact` would book that span twice."""
    out = attribute_aborted_seconds(
        LIVE, [{"stage": "verify_complete_artifact", "latency_ms": 30000}], WALL
    )
    assert "llm:aborted:verify_complete_artifact" not in out
    # An abort at a different stage is unaffected by the skip.
    out2 = attribute_aborted_seconds(
        LIVE,
        [
            {"stage": "verify_complete_artifact", "latency_ms": 30000},
            {"stage": "assess_patient_context", "latency_ms": 5000},
        ],
        WALL,
    )
    assert out2["llm:aborted:assess_patient_context"] == 5.0
    assert "llm:aborted:verify_complete_artifact" not in out2
