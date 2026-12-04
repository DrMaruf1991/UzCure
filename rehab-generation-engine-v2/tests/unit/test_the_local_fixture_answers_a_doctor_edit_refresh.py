"""LLM_FIXTURE_MODE answers the doctor-edit refresh in the request format it is sent.

The refresh (presentation_propagation) sends ONE translation request keyed by
sentence id - {"e0": {"path", "source_language", "text", "targets": ["ru", "uz",
"uz_cyrl"]}} - and ONE check keyed the same way. The fixture still answered the
retired per-language format ({"translations": {"ru": {...}}}): it read the
sentence ids as languages, `in_script(text, "e0")` raised (PlanLanguage("e0")),
and every refresh run on fixtures failed PRESENTATION_REFRESH_FAILED, so a local
or staging-on-fixtures doctor edit could never be presented again.

LLM_FIXTURE_MODE is admitted only for ENVIRONMENT development/test
(Settings.validate_fixture_mode); staging runs ENVIRONMENT=development, so the
flag is admissible there (it is false today), never in production.
"""
import asyncio
import time
from copy import deepcopy
from types import SimpleNamespace

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.presentation_propagation import propagate
from app.features.plan_generation.infrastructure.fixture_provider import FixtureLLMProvider, in_script

PLAN = {"reassessment": ["Walk 20 metres twice a day.", "Rise from a firm chair 5 times."],
        "phases": [{"goal": "Rise safely.", "exercises": [
            {"exercise_id": None, "need_id": "n1", "sets": 2, "reps": 8,
             "notes": "Stop if the left knee hurts."}]}]}


def _refresh(master, previous=None, previous_master=None):
    provider = FixtureLLMProvider()
    reuse = {}
    if previous is not None:
        reuse = {lang: p.reusable_texts(master, p._verified_texts(previous_master, previous, lang) or {})
                 for lang in p.LANGUAGES[1:]}
    views, final, provenance = asyncio.run(propagate(
        master=master, requested="ru", reuse=reuse, call=provider.call_with_tool,
        record=lambda stage, items, response: SimpleNamespace(operation=stage),
        outcome=SimpleNamespace(calls=[]), deadline=time.monotonic() + 200.0))
    return views, final, provenance, provider


def test_the_fixture_answers_the_refresh_translation_and_check_by_sentence_id():
    views, final, _, provider = _refresh(p.make_master(deepcopy(PLAN)))
    assert [call["stage"] for call in provider.calls] == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    assert all(call["source"] == "synthesised" for call in provider.calls)
    for lang in p.LANGUAGES[1:]:
        row = views["presentations"][lang]
        assert row["state"] == "READY", row
        assert set(row["text_by_path"]) == set(p._authored_texts(final))
        marker = in_script(f"[{lang} fixture] ", lang)
        assert all(text.startswith(marker) for text in row["text_by_path"].values()), row["text_by_path"]
    assert views["displayed_language"] == "ru"


def test_the_fixture_normalizes_a_doctor_edit_written_in_uzbek_cyrillic():
    master = p.make_master(deepcopy(PLAN))
    doctor = "Чап тиззада оғриқ бўлса, машқни тўхтатинг; 10 дақиқа дам олинг."
    pending = {**master, p.LOCALIZED_EDIT_KEY: {
        "language": "uz-cyrl", "text_by_path": {"phases.0.exercises.0.notes": doctor}}}
    pending["revision"] = p.master_revision_of(pending)
    views, final, provenance, provider = _refresh(pending)
    assert [call["stage"] for call in provider.calls] == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    english = final["plan"]["phases"][0]["exercises"][0]["notes"]
    assert english.startswith("[en fixture] ") and "10" in english
    assert p.pending_localized_edit(final) is None
    assert provenance["sentences"] == {"phases.0.exercises.0.notes": {"en": english, "text": doctor}}
    for lang in p.LANGUAGES[1:]:
        assert views["presentations"][lang]["state"] == "READY", views["presentations"][lang]
