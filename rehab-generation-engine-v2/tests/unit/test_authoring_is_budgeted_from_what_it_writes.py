"""The English base was set below what English actually writes.

MEASURED across 48 authoring calls on both environments.

ENGLISH ONLY — and English is the base the language ratios multiply:

    runs 18   median 11 280   p90 14 249   max 14 591
    runs above the 10240 base: 13 of 18

ALL FOUR LANGUAGES:

    runs 48   median 13 139   p90 16 257   max 17 447

So every language was authoring at or over its own limit, and Uzbek Cyrillic —
median 15 192 against an effective ceiling of 15 770 — had four per cent of room.
This is the same defect as layer 1's 4096 ceiling that 42 of 45 runs exceeded,
one stage further down.

It also answers why English is not much faster than the others despite needing
no translation. Median AUTHORING latency is 154 s for English, 157 s Russian,
158 s Uzbek, 201 s Uzbek Cyrillic, at 94-99 output tokens per second for the
first three and 84 for Cyrillic. The languages differ almost entirely in HOW
MANY tokens they emit — English 11 731, the others 14 660 to 15 192 — not in how
fast they are written.
"""

from __future__ import annotations

from dataclasses import MISSING, fields

from app.features.plan_generation.application.candidate_budget import CaseSignal, budget_for

AUTHOR = "author_grounded_rehabilitation_plan"
ENGLISH_P90 = 14249
ENGLISH_MAX = 14591
ALL_LANGUAGE_MAX = 17447


def _signal(**over) -> CaseSignal:
    base = {f.name: f.default for f in fields(CaseSignal) if f.default is not MISSING}
    base.update(over)
    return CaseSignal(**base)


def test_the_english_base_covers_what_english_writes():
    assert budget_for(AUTHOR, _signal(), language="en").max_output_tokens > ENGLISH_P90


def test_english_clears_the_largest_english_plan_observed():
    assert budget_for(AUTHOR, _signal(), language="en").max_output_tokens > ENGLISH_MAX


def test_every_non_english_language_clears_the_largest_plan_observed_anywhere():
    """17 447 was written in a non-English language, so it is the number those
    ceilings have to hold. Asserting it against ENGLISH would be asserting that
    English needs room for a Cyrillic plan."""
    for language in ("ru", "uz", "uz-cyrl"):
        room = budget_for(AUTHOR, _signal(), language=language).max_output_tokens
        assert room > ALL_LANGUAGE_MAX, (language, room)


def test_uzbek_cyrillic_is_no_longer_authoring_with_four_per_cent_of_room():
    """Its median was 15 192 against an effective 15 770 — four per cent.

    The room it has now is bounded by TIME, not by the language ratio: at 84
    tokens per second, the 220 usable seconds of a first attempt carry 18 480.
    The bar is therefore the largest plan actually observed in any language,
    17 447, not an arbitrary multiple of the median.
    """
    room = budget_for(AUTHOR, _signal(), language="uz-cyrl").max_output_tokens
    assert room > ALL_LANGUAGE_MAX, room
    assert room > 15192 * 1.2, room


def test_this_buys_room_and_not_deliberation():
    budget = budget_for(AUTHOR, _signal(), language="en")
    assert budget.routing_tier == "balanced"
    assert budget.thinking_effort == "medium"


def test_a_longer_case_still_earns_more_on_top():
    plain = budget_for(AUTHOR, _signal(), language="en").max_output_tokens
    longer = budget_for(AUTHOR, _signal(case_words=4000), language="en").max_output_tokens
    assert longer >= plain
