"""The claim graph is authored in the patient's language; the budget must be too.

`ground_claims` passes `output_language` into the payload and the prompt requires
every human-readable string to use it. The output budget was a frozen constant
keyed only on complexity class, with no term for language at all.

Measured on this system's own registry -- 2,461 exercises with four parallel
human translations -- the same clinical content costs 1.67x more tokens in
Russian and 2.24x in Uzbek-Cyrillic than in English. So an English graph that
just fits 12,288 tokens needs roughly 20,500 in Russian against an unmoved
ceiling.

Production, 2026-09-02, on the deployed build: a 6,691-char Russian case died
LLM_TRUNCATED after ~7 minutes and $1.53 with attempt_count 1, while a
5,493-char Uzbek case of comparable token weight succeeded. With no margin,
which side of a fixed ceiling a case lands on is close to a coin flip.

G1 (2026-09-03, audit A-F7): the language-scaled window is capped at
`LANGUAGE_SCALED_OUTPUT_CEILING` = 16384. Two tests were DELETED here because
they pinned the retired 65536 wire ceiling:
  * test_russian_clears_the_size_that_actually_failed (ru >= 20000 tokens)
  * test_the_worker_applies_it_and_respects_an_ops_override (the job watchdog
    scaled by language - retired under audit C-C7; the watchdog is now a hard
    900 s ceiling and every stage is capped per call instead).
`test_uzbek_cyrillic_is_the_most_expensive` is kept on a route small enough
that both languages sit under the cap, which is where the ordering is still a
fact.
"""

from __future__ import annotations


def test_the_worker_watchdog_is_a_hard_ceiling_not_scaled_by_language():
    """G1 (audit C-C7): the watchdog was scaled by language up to 2,295 s for
    uz-Cyrl, inside which a single verification call was issued with 960 s.
    The watchdog is now min(budget, 900) and an ops override is still honoured
    as the budget source."""
    import inspect

    from app.features.plan_generation.jobs import worker

    src = inspect.getsource(worker)
    assert worker._JOB_WATCHDOG_CEILING_S == 900
    assert "timeout_s = min(int(timeout_s), _JOB_WATCHDOG_CEILING_S)" in src
    assert "plan_timeout_scaled_for_language" not in src
    assert 'if budget_source in ("env_override", "runtime_override")' in src, (
        "an operator who names a deadline must still be the budget source"
    )
