"""A flagged sentence is held by name and its language is delivered; a refresh fixes only that sentence.

OWNER DECISION 2 (2026-10-16): measured on staging e6c0b2ef, 8 of 8 withheld locale
views were withheld by exactly one sentence the verifier did not confirm, with no
machine path to reopen a generated master. The sentence is now HELD (held_paths),
the language is READY and delivered with it marked, completion is never "complete"
while one is held, approval refuses PRESENTATION_TEXT_HELD until the doctor attests
or edits it, and a refresh translates and checks only the held sentence.

Measured on preview 2026-10-07: the fidelity check flagged ru 1.8%, uz 6.3%,
uz-cyrl 6.4% of sentences, and one flag left the locale UNVERIFIED for the
whole plan. The retired stage then repaired the flagged sentence in a second
paid round. Under the three-call contract (owner, 2026-10-09) there is no repair
or recheck call: VERIFY's multilingual verdict decides each sentence, a
language is READY only when every sentence of it was confirmed (fail closed),
and the sentences that were confirmed travel as reuse evidence, so a refresh
translates and checks only the flagged sentence - one translation, one check.
"""
from app.features.plan_generation.application import plan_presentations as p
from tests.unit.refresh_double import RefreshDouble, author_pairs, confirmed, refresh, translation_of

PLAN = {"phases": [{"goal": "Walk 20 metres with the frame twice a day.", "exercises": [
    {"exercise_id": None, "need_id": "n1", "sets": 2, "reps": 8,
     "notes": "Stand up from a firm chair and sit down slowly.",
     "precautions": "Stop if you become breathless, dizzy or unsteady."}]}]}
GOAL = PLAN["phases"][0]["goal"]


def _derive(*, reject=lambda english, lang: False, change=None):
    master = p.make_master(PLAN)
    pairs = author_pairs(master)
    if change:
        change(pairs)
    return master, p.derive_presentations(master=master, requested="uz", pairs=pairs,
                                          fidelity=confirmed(pairs, reject=reject))


def test_a_flagged_sentence_is_held_by_name_and_its_language_is_delivered():
    _, views = _derive(reject=lambda english, lang: lang == "uz" and english == GOAL)
    uz = views["presentations"]["uz"]
    assert (uz["state"], uz["reason"]) == ("READY", p.HELD_SENTENCES_REASON)
    assert list(uz["held_paths"]) == ["phases.0.goal"] and uz["held_paths"]["phases.0.goal"]["en"] == GOAL
    # Every sentence is delivered; the held one is marked, not hidden and not verified.
    assert set(uz["text_by_path"]) == set(p.presentation_texts(PLAN))
    assert all(views["presentations"][lang]["state"] == "READY" and not views["presentations"][lang].get("held_paths")
               for lang in ("ru", "uz-cyrl"))
    assert views["displayed_language"] == "uz"


def test_a_changed_number_closes_its_language_even_when_the_verifier_confirmed_it():
    def drift(pairs):
        pairs[GOAL]["ru"] = pairs[GOAL]["ru"].replace("20", "200")
    _, views = _derive(change=drift)
    ru = views["presentations"]["ru"]
    assert (ru["state"], ru["reason"], ru["text_by_path"]) == ("UNVERIFIED", "numeric_prose_drift", {})
    assert views["presentations"]["uz"]["state"] == "READY"
    assert views["displayed_language"] == "uz"


def test_only_the_flagged_sentence_is_translated_and_checked_again_in_a_refresh():
    master, views = _derive(reject=lambda english, lang: lang == "uz" and english == GOAL)
    double = RefreshDouble(translate=lambda text, lang: translation_of(text, lang) + " fixed")
    fixed, _, _, _ = refresh(master, double, requested="uz", previous=views)
    assert double.stages() == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    assert double.translated_paths() == ["phases.0.goal"]
    assert set(double.checked()) == {"phases.0.goal"} and set(double.checked()["phases.0.goal"]) == {"uz"}
    uz = fixed["presentations"]["uz"]
    assert uz["state"] == "READY", uz
    assert uz["text_by_path"]["phases.0.goal"].endswith(" fixed")
    # Every other sentence is the one VERIFY confirmed at generation; the held one was never reused.
    assert {path: text for path, text in uz["text_by_path"].items() if path != "phases.0.goal"} == {
        path: text for path, text in views["presentations"]["uz"]["text_by_path"].items() if path != "phases.0.goal"}
    assert not uz.get("held_paths")
    assert all(fixed["presentations"][lang]["state"] == "READY" for lang in p.LANGUAGES)
    assert fixed["displayed_language"] == "uz"


def test_a_sentence_the_refresh_check_rejects_again_stays_held_and_its_language_delivered():
    master, views = _derive(reject=lambda english, lang: lang == "uz" and english == GOAL)
    double = RefreshDouble(judge=lambda row, lang, text: False)
    again, _, _, _ = refresh(master, double, requested="uz", previous=views)
    assert double.stages() == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]  # no third request
    uz = again["presentations"]["uz"]
    assert (uz["state"], list(uz["held_paths"])) == ("READY", ["phases.0.goal"])
    assert again["displayed_language"] == "uz"
