"""Job 788d3d4: unprovided restrictions became absent restrictions in Uzbek.

This proves the shared author instruction/schema boundary, not model quality.
The live verifier correctly held the mistranslations; that gate must stay shut.
"""
import pytest

from app.features.plan_generation.application import llm_functions as functions
from app.features.plan_generation.application import plan_presentations as p

EN = ("No current acute signal: the case history documents no fever, wound drainage, chest pain, "
      "or shortness of breath at rest. The missing surgeon-specific movement restrictions are "
      "disclosed to the Doctor and the plan can be written around them conservatively.")
LIVE = {
    "ru": ("Текущих острых признаков нет: в анамнезе отмечено отсутствие лихорадки, выделений из раны, "
           "боли в груди или одышки в покое. Не предоставленные ограничения движений от хирурга "
           "раскрыты врачу; план можно составить с осторожностью с учетом этого."),
    "uz": ("Hozirgi oʻtkir belgi yoʻq: holat tarixida isitma, yaradan ajralma, koʻkrak ogʻrigʻi yoki "
           "tinch holatda hansirash yoʻqligi qayd etilgan. Jarroh belgilagan harakat cheklovlarining "
           "yoʻqligi Shifokorga maʼlum qilingan va reja ularni ehtiyotkorlik bilan hisobga olib yozilishi mumkin."),
    "uz-cyrl": ("Ҳозирги ўткир белги йўқ: ҳолат тарихида иситма, ярадан ажралма, кўкрак оғриғи ёки "
                "тинч ҳолатда ҳансираш йўқлиги қайд этилган. Жарроҳ белгилаган ҳаракат чекловларининг "
                "йўқлиги Шифокорга маълум қилинган ва режа уларни эҳтиёткорлик билан ҳисобга олиб ёзилиши мумкин."),
}


@pytest.mark.parametrize("base", [{"type": "string", "minLength": 1},
                                  {"type": ["string", "null"]}])
def test_every_authored_text_preserves_information_state(base):
    contract = functions.AUTHOR_INFORMATION_STATE_CONTRACT
    assert "not documented" in contract and "confirmed absent" in contract
    assert "information is unavailable" in contract
    assert contract in functions.AUTHOR_PRESENTATION_TEXTS_PROMPT
    assert contract in functions.four_language_text_schema(base)["description"]


def test_actual_three_stage_author_receives_information_state_contract():
    from tests.unit.test_the_author_writes_every_presented_text_in_four_languages import _run

    outcome, provider = _run()
    assert outcome.artifact is not None
    assert functions.AUTHOR_INFORMATION_STATE_CONTRACT in "\n".join(
        block.get("text", "") for block in provider.request.system)
    assert len(provider.calls) == 3


def test_live_wrong_uzbek_disclosure_remains_held_for_both_scripts():
    # Recorded verifier call 1871: both Uzbek values were explicitly false.
    rows = [{"disclosure_id": "absence_9cc8df0217634d72af815d3893134453_5",
             "text": EN, "verification": "verified", "source_kind": "assessment_missing_fact"}]
    review = p.derive_review_presentations(rows, {EN: LIVE},
                                          {EN: {"ru": True, "uz": False, "uz-cyrl": False}})
    for language in ("uz", "uz-cyrl"):
        held = review["languages"][language]["held_paths"]
        assert len(held) == 1
        sentence = next(iter(held.values()))
        assert sentence["problem"] == "semantic_fidelity_not_verified"
        assert sentence["text"] == LIVE[language]
