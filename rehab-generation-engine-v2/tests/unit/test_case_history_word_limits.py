"""The doctor's case history is 20 to 900 words, refused - never truncated.

Before: `case_history_text: str = Field(min_length=20)` - twenty CHARACTERS, no
maximum, so a four-word note was admitted and any length was accepted.
"""

import pytest
from pydantic import ValidationError

from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.features.plan_generation.domain.case_history_limits import (
    CASE_HISTORY_MAX_WORDS,
    CASE_HISTORY_MIN_WORDS,
    case_history_word_count,
    case_history_word_problem,
)

WORDS = {
    "en": "patient walks with a cane after knee surgery",
    "ru": "пациент ходит с тростью после операции на колене",
    "uz": "bemor tizza operatsiyasidan keyin tayoq bilan yuradi",
    "uz-Cyrl": "бемор тизза операциясидан кейин таёқ билан юради",
}


def _text(language: str, words: int) -> str:
    pool = WORDS[language].split()
    return " ".join(pool[i % len(pool)] for i in range(words))


def test_limits_are_the_owners_rule():
    assert (CASE_HISTORY_MIN_WORDS, CASE_HISTORY_MAX_WORDS) == (20, 900)


@pytest.mark.parametrize("language", sorted(WORDS))
@pytest.mark.parametrize("words", [20, 21, 450, 899, 900])
def test_in_range_histories_are_admitted_in_every_language(language, words):
    request = GeneratePlanRequestDTO(case_history_text=_text(language, words))
    assert case_history_word_count(request.case_history_text) == words


@pytest.mark.parametrize("language", sorted(WORDS))
@pytest.mark.parametrize(("words", "code"), [(19, "CASE_HISTORY_TOO_SHORT"), (5, "CASE_HISTORY_TOO_SHORT"), (901, "CASE_HISTORY_TOO_LONG"), (1400, "CASE_HISTORY_TOO_LONG")])
def test_out_of_range_histories_are_refused_with_their_count(language, words, code):
    with pytest.raises(ValidationError) as caught:
        GeneratePlanRequestDTO(case_history_text=_text(language, words))
    message = str(caught.value)
    assert code in message and f"has {words} words" in message


def test_a_long_character_run_of_few_words_is_still_too_short():
    """Twenty characters used to be enough; four words are not a history."""
    with pytest.raises(ValidationError, match="CASE_HISTORY_TOO_SHORT"):
        GeneratePlanRequestDTO(case_history_text="Postoperative knee arthroplasty rehabilitation")


def test_whitespace_does_not_count_as_words_and_nothing_is_truncated():
    padded = "  ".join(_text("en", 20).split()) + "\n\n\t"
    request = GeneratePlanRequestDTO(case_history_text=padded)
    assert request.case_history_text == padded  # admitted unchanged, not normalised or cut
    assert case_history_word_problem(padded) is None


def test_the_four_supplied_complex_cases_are_admitted():
    """The owner's complex spine/neuro/trauma cases are 786-862 words each."""
    for words in (786, 862, 839, 829):
        assert case_history_word_problem(_text("ru", words)) is None
