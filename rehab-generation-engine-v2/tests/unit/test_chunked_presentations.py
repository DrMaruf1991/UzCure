"""A large plan is presented in every language, whole or not at all, with no split.

Measured on preview (2026-10-07): four complex cases near the 900-word limit
carried 12.8k-22.6k characters of authored English prose (110-238 fields). The
retired presentation stage translated that in chunks, per locale, after the
clinical calls, and missed its deadline. Under the three-call contract (owner,
2026-10-09) AUTHOR writes every text in four languages and VERIFY judges them in
its one call, so a generation's presentations are DERIVED with no request at
all; a doctor's edit is refreshed by one translation request and one check
covering every changed sentence (presentation_propagation), bounded by
MAX_SOURCE_CHARS and refused before any spend beyond it.

The guarantees kept: the largest measured master is presented in every language;
one failed sentence withholds only its own language, never partial text; a
source beyond the bound is refused before any request; nothing is split.
"""
import asyncio
import time
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.presentation_propagation import PropagationRefused, propagate
from tests.unit.refresh_double import RefreshDouble, author_pairs, confirmed, refresh

# The largest authored source measured on preview (2026-10-07).
LARGEST_MEASURED_SOURCE_CHARS = 22_600


def _complex_plan(exercises=15, phases=3, field_chars=170):
    """A master shaped like the measured multimorbid one: per-exercise clinical prose."""
    def text(tag):
        return (f"{tag}: keep the left knee below 90 degrees and stop for chest pain; "
                + "rest two minutes between sets and report dizziness. " * 4)[:field_chars]
    plan = {"phases": [], "reassessment": [text(f"reassess {i}") for i in range(4)],
            "uncertainty": [text(f"uncertain {i}") for i in range(6)]}
    for ph in range(phases):
        plan["phases"].append({"goal": text(f"goal {ph}"), "exercises": [
            {"exercise_id": None, "need_id": f"n{ph}-{e}", "sets": 2, "reps": 8,
             "notes": text(f"notes {ph}.{e}"), "precautions": text(f"precautions {ph}.{e}"),
             "progression": text(f"progression {ph}.{e}"), "regression": text(f"regression {ph}.{e}"),
             "monitoring": text(f"monitoring {ph}.{e}")}
            for e in range(exercises // phases)]})
    return plan


def _source_chars(master):
    return sum(len(text) for text in p._authored_texts(master).values())


def _largest_measured_master():
    master = p.make_master(_complex_plan(exercises=24, field_chars=180))
    assert LARGEST_MEASURED_SOURCE_CHARS <= _source_chars(master) <= p.MAX_SOURCE_CHARS
    return master


def test_the_largest_measured_master_is_derived_in_every_language_with_no_request():
    master = _largest_measured_master()
    pairs = author_pairs(master)
    views = p.derive_presentations(master=master, requested="uz", pairs=pairs, fidelity=confirmed(pairs))
    for lang in p.LANGUAGES[1:]:
        row = views["presentations"][lang]
        assert row["state"] == "READY", row
        assert set(row["text_by_path"]) == set(p._authored_texts(master))
    assert views["displayed_language"] == "uz"


def test_the_largest_measured_master_is_refreshed_whole_in_one_translation_and_one_check():
    master = _largest_measured_master()
    double = RefreshDouble()
    views, _, _, _ = refresh(master, double, requested="uz")
    assert double.stages() == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    assert sorted(double.translated_paths()) == sorted(p._authored_texts(master))
    for lang in p.LANGUAGES[1:]:
        row = views["presentations"][lang]
        assert row["state"] == "READY", row
        assert set(row["text_by_path"]) == set(p._authored_texts(master))


def test_one_failed_sentence_withholds_only_its_language_and_never_shows_partial_text():
    master = _largest_measured_master()
    last = list(p._authored_texts(master).values())[-1]
    # At generation: VERIFY rejected one uz sentence.
    pairs = author_pairs(master)
    views = p.derive_presentations(master=master, requested="uz", pairs=pairs,
                                   fidelity=confirmed(pairs, reject=lambda english, lang: lang == "uz" and english == last))
    # OWNER DECISION 2 (2026-10-16): a sentence the verifier did not confirm is HELD by
    # name and its language is delivered with it marked; approval refuses
    # PRESENTATION_TEXT_HELD until the doctor attests or edits it. Nothing held is
    # presented as verified. (Previously the whole language closed: measured on staging
    # e6c0b2ef, 8 of 8 withheld locale views were one such sentence.)
    uz = views["presentations"]["uz"]
    assert (uz["state"], uz["reason"]) == ("READY", p.HELD_SENTENCES_REASON)
    held_path = next(path for path, text in p._authored_texts(master).items() if text == last)
    assert set(uz["held_paths"]) == {held_path} and set(uz["text_by_path"]) == set(p._authored_texts(master))
    assert views["presentations"]["ru"]["state"] == views["presentations"]["uz-cyrl"]["state"] == "READY"
    assert views["displayed_language"] == "uz"
    # In a refresh: the check rejected the same sentence; it stays held, the language delivered.
    double = RefreshDouble(judge=lambda row, lang, text: not (lang == "uz" and row["text"] == last))
    views, _, _, _ = refresh(master, double, requested="uz")
    uz = views["presentations"]["uz"]
    assert (uz["state"], set(uz["held_paths"])) == ("READY", {held_path})
    assert views["presentations"]["ru"]["state"] == views["presentations"]["uz-cyrl"]["state"] == "READY"
    assert views["displayed_language"] == "uz"


def test_a_refresh_source_beyond_the_bound_is_refused_before_any_request():
    master = p.make_master(_complex_plan(exercises=60, phases=3, field_chars=400))
    assert _source_chars(master) > p.MAX_SOURCE_CHARS
    double = RefreshDouble()
    with pytest.raises(PropagationRefused) as refused:
        asyncio.run(propagate(master=master, requested="ru", reuse={}, call=double,
                              record=lambda *args: SimpleNamespace(), outcome=SimpleNamespace(calls=[]),
                              deadline=time.monotonic() + 200.0))
    assert refused.value.code == "PRESENTATION_REFRESH_SOURCE_EXCEEDS_BOUND"
    assert double.requests == []
