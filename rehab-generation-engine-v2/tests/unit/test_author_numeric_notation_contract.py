"""All four authored texts must meet the unchanged numeric fidelity guard.

Live synthetic job915b1c: English number words plus translated digits were
semantically accepted by VERIFY but correctly refused by the digit comparator.
This checks the AUTHOR instruction boundary, not live language quality.
"""

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application import llm_functions as functions


@pytest.mark.parametrize("base", [
    {"type": "string", "minLength": 1},
    {"type": "string", "minLength": 1, "description": "A supported statement."},
    {"type": ["string", "null"], "description": "An optional statement."},
])
def test_author_explicitly_instructs_english_and_every_translation_on_number_notation(base):
    contract = functions.AUTHOR_NUMERICAL_NOTATION_CONTRACT
    assert contract in functions.AUTHOR_PRESENTATION_TEXTS_PROMPT
    leaf = functions.four_language_text_schema(base)
    assert contract in leaf["description"]
    texts = leaf.get("properties") or leaf["anyOf"][0]["properties"]
    assert set(texts) == set(functions.FOUR_LANGUAGE_KEYS)
    if base.get("description"):
        assert base["description"] in leaf["description"]


def test_actual_three_call_pipeline_sends_the_numeric_contract_in_author_request():
    from tests.unit.test_the_author_writes_every_presented_text_in_four_languages import _run

    outcome, provider = _run()
    assert outcome.artifact is not None
    assert functions.AUTHOR_NUMERICAL_NOTATION_CONTRACT in "\n".join(
        block.get("text", "") for block in provider.request.system)
    assert len(provider.calls) == 3


def test_word_to_digit_reproduction_stays_fail_closed():
    assert not p.same_numbers("Five weeks after surgery", "Через 5 недель после операции")
    assert p.presentation_text_problem("Five weeks after surgery", "Через 5 недель после операции", "ru") == "numeric_prose_drift"


@pytest.mark.parametrize("translated", [
    "Через 5 недель: 2 раза по 10 повторений.",
    "5 haftadan keyin: 2 marta 10 takror.",
    "5 ҳафтадан кейин: 2 марта 10 такрор.",
])
def test_consistent_digit_notation_preserves_numbers_across_all_translations(translated):
    assert p.same_numbers("After 5 weeks: 2 sets of 10 repetitions.", translated)
    for changed in (translated.replace("5", "6"), translated.replace("10", ""), translated + " 3"):
        assert not p.same_numbers("After 5 weeks: 2 sets of 10 repetitions.", changed)


EN_4DF1 = ("Sitting is limited to 20 minutes at a time in the signed surgical instruction, "
           "after which position must change.")


def test_author_contract_requires_digit_parity_with_its_own_english():
    """Staging 4df1: en {20} vs translations {20, 1} withheld three languages."""
    contract = functions.AUTHOR_NUMERICAL_NOTATION_CONTRACT
    assert "exactly the digit numbers its own en text" in contract
    assert "never add a digit for a quantity the English leaves implicit" in contract


@pytest.mark.parametrize("language,live,parity", [
    ("ru", "В подписанном указании хирурга сидение ограничено 20 минутами за 1 раз, после чего нужно изменить положение.",
           "В подписанном указании хирурга сидение ограничено 20 минутами за раз, после чего нужно изменить положение."),
    ("uz", "Jarrohning imzolangan koʻrsatmasida 1 martalik oʻtirish 20 daqiqa bilan cheklangan, soʻng holat almashtiriladi.",
           "Jarrohning imzolangan koʻrsatmasida bir martalik oʻtirish 20 daqiqa bilan cheklangan, soʻng holat almashtiriladi."),
])
def test_the_live_4df1_pair_stays_fail_closed_and_parity_passes(language, live, parity):
    assert not p.same_numbers(EN_4DF1, live)
    assert p.same_numbers(EN_4DF1, parity)
