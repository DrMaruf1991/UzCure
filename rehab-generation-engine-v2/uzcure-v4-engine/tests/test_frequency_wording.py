"""A medicine's frequency is read once (production 2026-11-23: every row printed it twice).

The case's frequency wording travels in `instructions` only when it says something the structured schedule does not.
Rows are the shapes of the 13 audited production/staging plans (synthetic names)."""
import pytest

from uzcure_v4.medication import frequency_facts, frequency_restates_schedule, rendered_schedule_facts


def row(**kw):
    base = {"doses_per_day": None, "as_needed": False, "max_doses_per_day": None, "interval_days": None,
            "dose_periods": [], "dose_times": [], "course_days": None, "open_course": False, "weekdays": []}
    return {**base, **kw}


RESTATES = [
    ("twice daily", row(doses_per_day=2)),
    ("once daily", row(doses_per_day=1)),
    ("daily", row(doses_per_day=1)),
    ("in the evening", row(doses_per_day=1, dose_periods=["evening"])),
    ("every evening", row(doses_per_day=1, dose_periods=["evening"])),
    ("daily in the evening", row(doses_per_day=1, dose_periods=["evening"])),
    ("before sleep", row(doses_per_day=1, dose_periods=["bedtime"])),
    ("at bedtime", row(doses_per_day=1, dose_periods=["bedtime"], open_course=True)),
    ("each morning", row(doses_per_day=1, dose_periods=["morning"])),
    ("as needed, up to three times daily", row(as_needed=True, max_doses_per_day=3)),
    ("up to three times daily as needed", row(as_needed=True, max_doses_per_day=3)),
    ("every other day", row(interval_days=2)),
]
SAYS_MORE = [
    ("as needed every 12 hours", row(as_needed=True)),            # the 12-hour limit is nowhere in the structure
    ("every 12 hours as needed", row(as_needed=True)),
    ("for pain, up to three times daily", row(as_needed=True, max_doses_per_day=3)),   # the indication
    ("one cycle every 21 days", row(interval_days=21)),
    ("before main meals, with individual adjustment", row(open_course=True)),
    ("before each main meal", row()),
    ("nightly", row(doses_per_day=1)),                            # a word the grammar does not know is information
    ("at night", row(dose_periods=["bedtime"], open_course=True)),
    ("twice daily", row(doses_per_day=3)),                        # the structure says something else: keep both
    ("in the evening", row(doses_per_day=1)),                     # the structure does not carry the period
    ("as needed", row(doses_per_day=1)),                          # the structure is not as-needed
    ("", row(doses_per_day=1)), (None, row(doses_per_day=1)),
]


@pytest.mark.parametrize("wording,structured", RESTATES)
def test_wording_that_only_restates_the_schedule_is_not_repeated(wording, structured):
    assert frequency_restates_schedule(wording, structured) is True


@pytest.mark.parametrize("wording,structured", SAYS_MORE)
def test_wording_that_says_more_or_disagrees_is_kept(wording, structured):
    assert frequency_restates_schedule(wording, structured) is False


def test_nothing_is_decided_from_an_unknown_phrase():
    facts, leftover = frequency_facts("every 12 hours as needed")
    assert ("as_needed", True) in facts and leftover  # the unknown words stay, so the wording is kept


def test_an_as_needed_row_states_no_daily_count():
    assert ("per_day", 1) not in rendered_schedule_facts(row(as_needed=True, doses_per_day=1))


def test_the_adapter_uses_the_rule_for_the_instruction_text():
    import inspect
    from uzcure_v4 import platform as P

    src = inspect.getsource(P.author)
    assert "frequency_restates_schedule(" in src and 'f"m{mi}.freq"' in src


# Astra review 2026-11-23: wordings that carry a sequence, a second regimen or a meal relation are information.
import pytest as _pytest  # noqa: E402
from uzcure_v4.medication import frequency_restates_schedule as _restates  # noqa: E402


@_pytest.mark.parametrize("wording,row", [
    ("twice daily for 7 days then twice daily for 7 days", {"doses_per_day": 2, "duration_days": 7}),
    ("twice daily for 7 days, twice daily for 7 days", {"doses_per_day": 2, "duration_days": 7}),
    ("morning for seven days then evening", {"dose_periods": ["morning", "evening"], "duration_days": 7}),
    ("once daily for 5 days then every other day", {"doses_per_day": 1, "duration_days": 5}),
    ("at lunchtime", {"dose_periods": ["midday"], "doses_per_day": 1}),
    ("three times daily followed by twice daily", {"doses_per_day": 3}),
])
def test_a_sequence_a_second_regimen_or_a_meal_relation_is_never_dropped(wording, row):
    assert _restates(wording, row) is False


@_pytest.mark.parametrize("wording,row", [
    ("twice daily", {"doses_per_day": 2}),
    ("morning and evening", {"dose_periods": ["morning", "evening"], "doses_per_day": 2}),
])
def test_a_plain_restatement_is_still_said_once(wording, row):
    assert _restates(wording, row) is True


# Production 2026-11-23, job 83984edf: the insulin row read "before main meals before meals".
from uzcure_v4.medication import wording_states as _states  # noqa: E402


@_pytest.mark.parametrize("wording,phrase,expected", [
    ("before main meals", "before meals", True),
    ("Before main meals", "before meals", True),
    ("after main meals", "after meals", True),
    ("with each meal", "with meal", True),
    ("take with food", "with food", True),
    # anything more than the bare phrase is a different statement: both texts are kept
    ("Before main meals, with individual correction", "before meals", True),
    ("with food twice daily", "with food", False),
    ("1 hour before meals", "before meals", False),
    ("before meals, except at night", "before meals", False),
    ("before main meals", "after meals", False),
    ("before main meals", "with food", False),
    ("meals before", "before meals", False),
    ("before bed", "before meals", False),
    ("", "before meals", False), ("before main meals", "", False), (None, None, False),
    # Astra reviews: negations, alternatives, other clauses, rejected instructions
    ("before bed, with meals", "before meals", False), ("before bed with meals", "before meals", False),
    ("not before meals", "before meals", False), ("before or after meals", "before meals", False),
    ("with or without food", "with food", False), ("before breakfast and evening meals", "before meals", False),
    ("do not take (before meals)", "before meals", False), ("do not take: before meals", "before meals", False),
    ("avoid: with food", "with food", False), ("never take (on an empty stomach)", "on an empty stomach", False),
    ("take after meals, not: before meals", "before meals", False),
    ("take without food; with food is prohibited", "with food", False),
    ("taking before meals is prohibited", "before meals", False),
    ("before meals is incorrect; take after meals", "before meals", False),
    # Astra review 3: a qualifier out of place is not the phrase
    ("take every before meals", "before meals", False), ("with food every", "with food", False),
    ("before meals every", "before meals", False), ("main before meals", "before meals", False),
    ("before main every meals", "before meals", False), ("take take before meals", "before meals", False),
    ("before all meals", "before meals", True), ("taken before meals", "before meals", True),
    ("before main meals, with individual adjustment", "before meals", True),   # live job 7a8e6b70
    ("before main meals with individual adjustment", "before meals", True),
    ("before main meals with individualized correction", "before meals", True),
    ("before main meals without individual adjustment", "before meals", False),
    ("before main meals with individual adjustment then stop", "before meals", False),
    ("not before main meals with individual adjustment", "before meals", False),
    ("before meals, not after meals", "before meals", False),
    ("before meals; actually take after meals", "before meals", False),
    ("before meals, with individual adjustment then stop", "before meals", False),
    # Astra review 4: a closed list of forms, not a grammar
    ("on the an main empty a stomach", "on an empty stomach", False), ("on an every empty stomach", "on an empty stomach", False),
    ("with every food", "with food", False), ("before a meals", "before meals", False), ("before every meals", "before meals", False),
    ("on an empty stomach", "on an empty stomach", True), ("with food", "with food", True), ("with every meal", "with meal", True),
])
def test_a_meal_phrase_is_dropped_only_when_the_kept_wording_states_it(wording, phrase, expected):
    assert _states(wording, phrase) is expected
