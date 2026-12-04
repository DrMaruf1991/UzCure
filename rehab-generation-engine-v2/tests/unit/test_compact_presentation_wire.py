"""Lossless request-local IDs shorten the wire, never clinical coverage.

Restated for the three-call contract (owner, 2026-10-09). The only presentation
requests left are the doctor-edit refresh's two (presentation_propagation): one
translation and one check, each keyed by a request-local sentence id ("e0",
"e1", ...) whose entry carries its complete field path as context and names its
targets. Retired with build_presentations: per-locale requests and repair rounds.

What still holds: an id expands only to its own sentence; nothing the answer adds
(an unknown id, a field path, an unasked language) is presented or judged; a
sentence that fails the deterministic contract (missing, a number changed) is
never sent to the checker and its language stays closed; a sentence that occurs
at several paths is presented at every one of them only from its one confirmed
translation, and a rejected verdict closes its language at every path.
"""
import json

import pytest

from app.features.plan_generation.application import plan_presentations as p
from tests.unit.refresh_double import RefreshDouble, refresh, targets, translation_of

# Identical prose at distinct paths, and one other sentence.
PLAN = {"reassessment": ["Check left arm on day 2.", "Check left arm on day 2.",
                         "Support the right arm on day 3."]}


def _wire(double, stage):
    request = next(r for r in double.requests if r.tool_name == stage)
    return request, json.loads(request.user_message)


def test_short_ids_carry_each_sentence_with_its_path_and_expand_only_after_validation():
    master = p.make_master(PLAN)
    double = RefreshDouble()
    views, _, _, _ = refresh(master, double)
    assert double.stages() == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    request, payload = _wire(double, p.TRANSLATE_STAGE)
    # Sequential ids; each entry is its sentence, its full path and its targets.
    assert list(payload["source"]["entries"]) == [f"e{i}" for i in range(len(payload["source"]["entries"]))]
    assert {row["path"]: row["text"] for row in payload["source"]["entries"].values()}.items() \
        <= p.presentation_texts(PLAN).items()
    assert all(row["source_language"] == "en" and row["targets"] == ["ru", "uz", "uz_cyrl"]
               for row in payload["source"]["entries"].values())
    assert targets(request, "translations") == {key: ["ru", "uz", "uz_cyrl"] for key in payload["source"]["entries"]}
    # One identical sentence is one question; its confirmed text is presented at both paths.
    assert sorted(row["text"] for row in payload["source"]["entries"].values()) == sorted(set(PLAN["reassessment"]))
    for lang in p.LANGUAGES[1:]:
        texts = views["presentations"][lang]["text_by_path"]
        assert views["presentations"][lang]["state"] == "READY"
        assert set(texts) == set(p.presentation_texts(PLAN))
        assert texts["reassessment.0"] == texts["reassessment.1"]


@pytest.mark.parametrize("alter", [
    lambda answer, payload: answer.update(e999={"ru": "extra"}),
    lambda answer, payload: answer.update({"reassessment.0": {"ru": "path injection"}}),
    lambda answer, payload: answer["e0"].update(en="unasked language"),
])
def test_an_extra_id_path_or_language_is_never_presented_or_judged(alter):
    double = RefreshDouble(alter=alter)
    views, _, _, _ = refresh(p.make_master(PLAN), double)
    _, translated = _wire(double, p.TRANSLATE_STAGE)
    check, judged = _wire(double, p.VERIFY_STAGE)
    assert set(judged["translations"]) <= set(translated["source"]["entries"])
    assert all(set(texts) <= set(translated["source"]["entries"][key]["targets"]) for key, texts in judged["translations"].items())
    assert targets(check, "faithful").keys() == judged["translations"].keys()
    for lang in p.LANGUAGES[1:]:
        row = views["presentations"][lang]
        assert row["state"] == "READY"
        assert not {"extra", "path injection", "unasked language"} & set(row["text_by_path"].values())


@pytest.mark.parametrize("damage", [
    lambda answer, payload: answer["e0"].pop("ru"),
    lambda answer, payload: answer["e0"].update(ru=answer["e0"]["ru"].replace("2", "99")),
])
def test_a_missing_or_drifted_sentence_is_never_judged_and_its_language_stays_closed(damage):
    double = RefreshDouble(alter=damage)
    views, _, _, _ = refresh(p.make_master(PLAN), double)
    # No repair round: the two requests are all there is.
    assert double.stages() == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    _, judged = _wire(double, p.VERIFY_STAGE)
    assert "ru" not in judged["translations"]["e0"]
    ru = views["presentations"]["ru"]
    assert (ru["state"], ru["text_by_path"]) == ("UNVERIFIED", {})
    assert all(views["presentations"][lang]["state"] == "READY" for lang in ("uz", "uz-cyrl"))


def test_a_rejected_verdict_closes_its_language_at_every_path_that_presents_the_sentence():
    double = RefreshDouble(judge=lambda row, lang, text: not (lang == "ru" and row["text"] == PLAN["reassessment"][0]))
    views, _, _, _ = refresh(p.make_master(PLAN), double)
    assert double.stages() == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    # OWNER DECISION 2 (2026-10-16): a sentence the verifier did not confirm is HELD by
    # name and its language is delivered with it marked; approval refuses
    # PRESENTATION_TEXT_HELD until the doctor attests or edits it. Nothing held is
    # presented as verified. (Previously the whole language closed: measured on staging
    # e6c0b2ef, 8 of 8 withheld locale views were one such sentence.)
    ru = views["presentations"]["ru"]
    # A rejected verdict holds the sentence at EVERY path that presents it.
    assert (ru["state"], set(ru["held_paths"])) == ("READY", {"reassessment.0", "reassessment.1"})
    # Only the confirmed sentence is reused by a later refresh; neither held path is.
    assert set(p._verified_texts(p.make_master(PLAN), views, "ru") or {}) == {"reassessment.2"}
    assert views["presentations"]["en"]["state"] == "READY"
    assert all(views["presentations"][lang]["state"] == "READY" for lang in ("uz", "uz-cyrl"))


def test_generation_presents_a_repeated_sentence_only_from_its_one_judged_translation():
    """At generation the author's pairs and the verifier's verdict are keyed by the
    exact English: a repeated sentence has one translation and one verdict, and a
    rejected verdict closes the language at every path."""
    master = p.make_master(PLAN)
    english = PLAN["reassessment"][0]
    pairs = {text: {lang: translation_of(text, lang) for lang in p.LANGUAGES[1:]} for text in set(PLAN["reassessment"])}
    fidelity = {text: {lang: not (lang == "uz" and text == english) for lang in p.LANGUAGES[1:]} for text in pairs}
    views = p.derive_presentations(master=master, requested="uz", pairs=pairs, fidelity=fidelity)
    # OWNER DECISION 2 (2026-10-16): a sentence the verifier did not confirm is HELD by
    # name and its language is delivered with it marked; approval refuses
    # PRESENTATION_TEXT_HELD until the doctor attests or edits it. Nothing held is
    # presented as verified. (Previously the whole language closed: measured on staging
    # e6c0b2ef, 8 of 8 withheld locale views were one such sentence.)
    uz = views["presentations"]["uz"]
    assert uz["state"] == "READY"
    assert set(uz["held_paths"]) == {"reassessment.0", "reassessment.1"}  # both occurrences, from the one verdict
    ru = views["presentations"]["ru"]
    assert ru["state"] == "READY" and ru["text_by_path"]["reassessment.0"] == ru["text_by_path"]["reassessment.1"]
    assert views["displayed_language"] == "uz"
