"""A run must not hand its lease back in the middle of work that is going well.

Runtime audit, 2026-09-06: four jobs show `attempt_count = 2` with 272.6 s,
306.9 s, 315.7 s and 275.8 s between `created_at` and `started_at`, and each gap
equals the first attempt's own stage latencies. Nothing had failed. The job's
lease was sized from the OPENING signal — case length alone, before layer 1 has
read anything — while layer 1 then classified the case complex, which
multiplies every later stage deadline by 1.5. The deadlines the run may
legitimately use then exceed the lease, the dispatch guard refuses the next
call, and the job is picked up by a second attempt.

Everything it costs is truth: `started_at` moves, so every reported wall time is
wrong, and the doctor's screen reads `attempt_count > 1` and says "This run was
interrupted and resumed" about a run nobody interrupted.

The lease is sized for the work the run MAY do. The job ceiling still bounds it.
"""

from __future__ import annotations

from app.features.plan_generation.application.candidate_budget import (
    MAX_CALL_DEADLINE_S,
    budget_for,
    opening_signal,
    worst_case_stage_deadline,
    CaseSignal,
)
from app.features.plan_generation.jobs import worker

STAGES = (
    "assess_patient_context",
    "author_grounded_rehabilitation_plan",
    "verify_complete_artifact",
)


def test_the_worst_case_deadline_covers_the_complex_multiplier():
    """IT COVERS THE DEADLINE THE CALL MAY ACTUALLY GET, which is the point.

    This asserted `worst == min(base * 1.5, MAX)` — a second, independent piece
    of deadline arithmetic that had to be kept in step with `budget_for` by hand,
    and was not. Both now come from `stage_deadline`, so the lease is checked
    against the call it has to cover rather than against a formula that once
    matched it.
    """
    complex_case = CaseSignal(
        case_words=3000, contradiction_count=2, unresolved_acute_count=1, evidence_conflict_count=1
    )
    assert complex_case.complexity_class == "complex"
    for stage in STAGES:
        for language in ("en", "ru", "uz", "uz-cyrl"):
            worst = worst_case_stage_deadline(stage, opening_signal(1000), language=language)
            assert worst >= budget_for(stage, opening_signal(1000), language=language).deadline_s
            assert worst >= budget_for(stage, complex_case, language=language).deadline_s, (
                f"{stage}/{language}: the lease reserves {worst}s for a call that may take "
                f"{budget_for(stage, complex_case, language=language).deadline_s}s"
            )
            assert worst <= MAX_CALL_DEADLINE_S


def test_the_lease_is_larger_than_the_deadlines_a_complex_case_may_use():
    for words in (200, 1000, 5200):
        signal = opening_signal(words)
        opening_sum = sum(budget_for(s, signal, language="ru").deadline_s for s in STAGES)
        worst_sum = sum(worst_case_stage_deadline(s, signal, language="ru") for s in STAGES)
        assert worst_sum >= opening_sum, words


def test_the_lease_still_fits_under_the_job_ceiling():
    """765 s of stages plus the finalisation reserve, under a 900 s ceiling."""
    from app.features.plan_generation.application.dispatch_budget import FINALIZATION_RESERVE_SECONDS

    signal = opening_signal(5200)
    total = FINALIZATION_RESERVE_SECONDS + sum(worst_case_stage_deadline(s, signal, language="uz-cyrl") for s in STAGES)
    assert total <= worker._JOB_WATCHDOG_CEILING_S, total


def test_the_worker_sizes_the_lease_from_the_worst_case():
    source = open(worker.__file__, encoding="utf-8").read()
    assert "worst_case_stage_deadline(stage, signal" in source
    assert "budget_for(stage, signal, language=cmd.output_language.value).deadline_s" not in source
