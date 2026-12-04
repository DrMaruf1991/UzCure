"""OWNER DECISION 2 (2026-10-16): hold the sentence, deliver the language.

STAGING 2026-10-16, builds e6c0b2ef/d8accf26, four fresh jobs (7d8c7a7d ru,
24a5784c uz, 30d1428c uz-Cyrl): 8 of 8 withheld locale views were withheld by
exactly ONE sentence the verifier did not confirm as equivalent, the generated
master is never refreshed (GENERATED_MASTER), and the doctor saw no plan in their
language. The three sentences read as faithful translations.

A sentence that passed every deterministic check (numbers, script, not an
English copy) but lacks the verifier's equivalence verdict is HELD by name: the
language is READY and delivered with that sentence present and marked, the row
names it (`held_paths`), completion counts it (never "complete" while held), the
projection shows it to the doctor (`held_sentences`), and approval refuses with
PRESENTATION_TEXT_HELD until the doctor attests or edits it. Nothing unverified is
presented as verified: the sentence is presented as held. A sentence that fails a
deterministic check still closes its language (fail closed, unchanged).
"""

from copy import deepcopy

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.generation_completion import generation_completion
from tests.unit.refresh_double import author_pairs, confirmed


@pytest.mark.parametrize("boundary", ["presentation_release", "plan_writer"])
def test_held_text_is_refused_at_the_release_boundary_before_any_write(boundary):
    from app.features.plan_generation.application.presentation_authority import require_requested_presentation
    from app.features.plan_generation.domain.errors import JobNotApprovable
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter

    master, views = _derive(reject=lambda english, lang: lang == "uz" and english == GOAL)
    result = {**deepcopy(PLAN), "__meta": {"artifact": {
        "clinical_master": master, "plan_presentations": views}}}

    class NeverWrite(SqlPlanWriter):
        def _resolve_patient_id(self, **kwargs):
            raise AssertionError("held text reached patient materialization")

    with pytest.raises(JobNotApprovable) as refused:
        if boundary == "presentation_release":
            require_requested_presentation(result)
        else:
            NeverWrite(None)._write_sync(job_id="held", doctor_id=7, clinic_id=11,
                                        result_json=result, approved_by_id=7)
    assert refused.value.reason == "PRESENTATION_TEXT_HELD"
    assert refused.value.details == {"language": "uz", "paths": ["phases.0.goal"]}

PLAN = {"phases": [{"goal": "Walk 20 metres with the frame twice a day.", "exercises": [
    {"exercise_id": None, "need_id": "n1", "sets": 2, "reps": 8,
     "notes": "Stand up from a firm chair and sit down slowly.",
     "precautions": "Stop if you become breathless, dizzy or unsteady."}]}]}
GOAL = PLAN["phases"][0]["goal"]


def _derive(*, reject=lambda english, lang: False, change=None, requested="uz"):
    master = p.make_master(deepcopy(PLAN))
    pairs = author_pairs(master)
    if change:
        change(pairs)
    return master, p.derive_presentations(master=master, requested=requested, pairs=pairs,
                                          fidelity=confirmed(pairs, reject=reject))


def test_one_unconfirmed_sentence_is_held_by_name_and_its_language_is_delivered():
    master, views = _derive(reject=lambda english, lang: lang == "uz" and english == GOAL)
    uz = views["presentations"]["uz"]
    assert uz["state"] == "READY" and uz["reason"] == p.HELD_SENTENCES_REASON
    assert set(uz["text_by_path"]) == set(p.presentation_texts(PLAN))
    assert list(uz["held_paths"]) == ["phases.0.goal"]
    held = uz["held_paths"]["phases.0.goal"]
    assert held["problem"] == "semantic_fidelity_not_verified" and held["en"] == GOAL
    assert held["text"] == uz["text_by_path"]["phases.0.goal"]
    assert views["displayed_language"] == "uz"
    body = p.materialize_presentation(master, uz, expected_language="uz")
    assert body["phases"][0]["goal"] == held["text"]
    assert all(views["presentations"][lang]["state"] == "READY" and not views["presentations"][lang].get("held_paths")
               for lang in ("ru", "uz-cyrl"))


def test_a_deterministic_failure_still_closes_its_language():
    def drift(pairs):
        pairs[GOAL]["ru"] = pairs[GOAL]["ru"].replace("20", "200")
    _, views = _derive(change=drift)
    ru = views["presentations"]["ru"]
    assert (ru["state"], ru["reason"], ru["text_by_path"]) == ("UNVERIFIED", "numeric_prose_drift", {})
    assert "held_paths" not in ru


def test_completion_counts_a_held_sentence_and_is_never_complete_while_one_is_held():
    master, views = _derive(reject=lambda english, lang: lang == "uz-cyrl" and english == GOAL)
    result = {"__meta": {"artifact": {"clinical_master": master, "plan_presentations": views}},
              "phases": deepcopy(PLAN["phases"])}
    completion = generation_completion(result)
    assert completion["locale_states"] == {"en": "READY", "ru": "READY", "uz": "READY", "uz-cyrl": "READY"}
    assert completion["held_sentences"] == {"uz-cyrl": 1}
    assert completion["state"] == "incomplete" and "uz-cyrl:text_held:1" in completion["reasons"]
    assert completion["initial_generation_complete"] is False
    master2, views2 = _derive()
    result2 = {"__meta": {"artifact": {"clinical_master": master2, "plan_presentations": views2}},
               "phases": deepcopy(PLAN["phases"])}
    assert generation_completion(result2)["state"] == "complete"
