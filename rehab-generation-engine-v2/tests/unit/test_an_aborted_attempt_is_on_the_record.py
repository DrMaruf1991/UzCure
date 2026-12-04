"""A dispatch that never returned still spent the doctor's time.

FOUND BY ASSERTION, NOT BY EYE. Staging job 1d637c7d (Uzbek Latin, build
de4e414, 2026-09-07), reported by `check-every-run-states-its-condition.mjs`:

    - 1 calls of unknown cost
    - the cost is partial
    - 1 provider call(s) nobody accounted for (expected 3, made 4)
    - 122.6s of 375.676s is unattributed

The durable ledger had it — `assess_patient_context: physical 2, calls 1,
aborted 1, unknown 1`, 206 s total — while `routing` showed one assess call of
85.8 s. Layer 1's first attempt ran about 120 seconds, was aborted, and the
retry succeeded on another model. A doctor waited 375 seconds and a third of the
wait belonged to an attempt the artifact never mentioned.

Two accounts, two sources: `physical_call_accounting` from the spend ledger,
which sees every dispatch, and `routing` / `segment_seconds` / `call_budget`
from `outcome.calls`, which an aborted attempt never joins. They disagreed on
every run with a retry and nothing compared them.

Confirmed live on production job 921a7356 after the fix: `aborted_attempts`
carries a 120 005 ms timeout and the budget balances at six of six.
"""

from __future__ import annotations

from app.features.plan_generation.application.candidate_runner import candidate_safety_meta
from tests.unit.outcome_double import outcome_double, three_layer_calls

ABORT = [{"stage": "assess_patient_context", "outcome": "timeout", "latency_ms": 120_000}]


def _run(aborted, physical):
    """The shape production records: the ledger counts every dispatch, so
    `physical_call_accounting` carries the aborted one and `calls` does not."""
    return outcome_double(
        three_layer_calls(),
        aborted_attempts=list(aborted),
        physical_call_accounting={"physical_calls": physical},
    )


def test_the_attempt_is_named_with_its_stage_and_cost():
    meta = candidate_safety_meta(
        _run([{"stage": "assess_patient_context", "outcome": "deadline", "latency_ms": 120_000}], 4)
    )
    assert meta["aborted_attempts"][0]["stage"] == "assess_patient_context"
    assert meta["aborted_attempts"][0]["latency_ms"] == 120_000
    assert meta["aborted_attempts"][0]["outcome"] == "deadline"


def test_a_clean_run_reports_none():
    meta = candidate_safety_meta(_run([], 3))
    assert meta["aborted_attempts"] == []
