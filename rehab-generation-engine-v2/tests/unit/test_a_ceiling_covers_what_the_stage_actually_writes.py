"""A stage may write as much as it has been observed writing, and no test may
claim a ceiling the provider is never given.

THIS FILE REPLACES `test_a_ceiling_and_its_deadline_are_one_budget.py`, WHOSE
PREMISE THE MEASUREMENT DISPROVED. That test asserted

    max_output_tokens <= deadline_s * tokens_per_second

— a ceiling must be small enough that the deadline could deliver all of it. Two
things are wrong with it, and together they cost three generations and five
rounds of tuning.

FIRST, THE CEILING IS NOT WHAT THE PROVIDER IS GIVEN.
`openai_provider._responses_total_output_budget` returns
`min(max(visible, 1024) * 2, _WIRE_OUTPUT_CAP)`, and `_WIRE_OUTPUT_CAP` is
24,576. Every visible ceiling from 12,288 upward therefore sends the IDENTICAL
request. A stage asking for 12,288 and a stage asking for 56,770 are one
envelope. Raising and cutting that number five times could not move the
provider's request by a single token — which is exactly what happened.

SECOND, A CEILING IS NOT A SCHEDULE. Tying it to `deadline * rate` forces one of
two bad ends: a deadline long enough to write the whole ceiling (300 s to author
in Cyrillic, before any work is known to need it), or a ceiling cut to what the
clock could deliver (14,336 for every language, erasing the language ratio and
capping authoring below the 17,353 tokens Uzbek Cyrillic has actually written).

WHAT IS TRUE, AND WHAT THIS FILE HOLDS: the budget the provider actually
receives must cover the most that stage has ever produced in that language.
The clock is a separate guard with its own evidence, in
`test_a_deadline_is_measured_latency_not_divided_tokens.py`.
"""

from __future__ import annotations

from dataclasses import MISSING, fields

import pytest

from app.features.plan_generation.application.candidate_budget import CaseSignal, budget_for
from app.features.plan_generation.infrastructure.openai_provider import (
    _WIRE_OUTPUT_CAP,
    _responses_total_output_budget,
)

# The largest reasoning-INCLUSIVE output a SINGLE physical call of this stage has
# produced in this language, from the durable ledger of 71 runs across production
# (059e3007) and staging (4048f16), 2026-09-06/07. `output_tokens` in that ledger
# carries reasoning, which is what the wire budget is spent against.
OBSERVED_MAX_OUTPUT_TOKENS = {
    ("assess_patient_context", "en"): 8698,
    ("assess_patient_context", "ru"): 6957,
    ("assess_patient_context", "uz"): 7178,
    ("assess_patient_context", "uz-cyrl"): 9010,
    ("author_grounded_rehabilitation_plan", "en"): 13217,
    ("author_grounded_rehabilitation_plan", "ru"): 16257,
    ("author_grounded_rehabilitation_plan", "uz"): 17447,
    ("author_grounded_rehabilitation_plan", "uz-cyrl"): 17353,
    ("verify_complete_artifact", "en"): 8971,
    ("verify_complete_artifact", "ru"): 11250,
    ("verify_complete_artifact", "uz"): 8950,
    ("verify_complete_artifact", "uz-cyrl"): 9923,
}
STAGES = (
    "assess_patient_context",
    "author_grounded_rehabilitation_plan",
    "verify_complete_artifact",
    "repair_rejected_artifact_paths",
)
LANGUAGES = ("en", "ru", "uz", "uz-cyrl")


def _signal(**over) -> CaseSignal:
    base = {f.name: f.default for f in fields(CaseSignal) if f.default is not MISSING}
    base.update(over)
    return CaseSignal(**base)


@pytest.mark.parametrize(("stage", "language"), sorted(OBSERVED_MAX_OUTPUT_TOKENS))
def test_the_provider_is_given_room_for_what_the_stage_has_written(stage, language):
    """THROUGH THE REAL PROVIDER FUNCTION, not a copy of its arithmetic. The
    budget the pipeline computes is only a claim until it has been through
    `_responses_total_output_budget`, which is where five rounds of raised
    ceilings quietly became the same number."""
    ceiling = budget_for(stage, _signal(), language=language).max_output_tokens
    wire = _responses_total_output_budget(ceiling)
    observed = OBSERVED_MAX_OUTPUT_TOKENS[(stage, language)]
    assert wire >= observed, (
        f"{stage}/{language}: the provider is given {wire} tokens for work measured "
        f"at {observed}; this stage truncates"
    )


@pytest.mark.parametrize(("stage", "language"), sorted(OBSERVED_MAX_OUTPUT_TOKENS))
def test_there_is_headroom_over_the_measured_maximum(stage, language):
    ceiling = budget_for(stage, _signal(), language=language).max_output_tokens
    observed = OBSERVED_MAX_OUTPUT_TOKENS[(stage, language)]
    assert _responses_total_output_budget(ceiling) >= observed * 1.25


def test_a_long_case_does_not_lose_the_room_a_short_one_had():
    """`long_case` and `very_long_case` multiply the ceiling. They must never
    reduce what reaches the provider."""
    for stage in STAGES:
        for language in LANGUAGES:
            plain = _responses_total_output_budget(
                budget_for(stage, _signal(), language=language).max_output_tokens
            )
            for words in (1500, 3500, 9000):
                longer = _responses_total_output_budget(
                    budget_for(stage, _signal(case_words=words), language=language).max_output_tokens
                )
                assert longer >= plain, f"{stage}/{language} at {words} words: {longer} < {plain}"


def test_the_wire_cap_is_stated_where_a_ceiling_is_chosen():
    """THE FACT THAT MADE FIVE ROUNDS OF TUNING USELESS, held as a test so the
    sixth round cannot happen: above half the wire cap, a larger visible ceiling
    buys nothing at all."""
    half = _WIRE_OUTPUT_CAP // 2
    assert _responses_total_output_budget(half) == _WIRE_OUTPUT_CAP
    assert _responses_total_output_budget(half * 4) == _WIRE_OUTPUT_CAP
    assert _responses_total_output_budget(half - 1024) < _WIRE_OUTPUT_CAP
