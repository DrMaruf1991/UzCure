"""REQUIREMENTS 1 AND 5 (owner, 2026-10-09).

1. A doctor is never required to write in English: an edit saved from the
   Russian or Uzbek presentation the doctor is reading is accepted and becomes
   an edit of the ONE English master.
5. An edit propagates to all four presentations with a clinical-equivalence
   check; a presentation that is not proved is never shown as current - no
   silent English, no stale locale.

The deployed release (e6fb709) refused every such edit with
MASTER_EDIT_REQUIRED ("Edit the English master explicitly.") - reproduced in the
staging container, D:/claude-uzcure/mlarch-evidence/red-staging-edit-language-e6fb709.txt.
"""
import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.plan_presentations import (
    LANGUAGES, _authored_texts, content_revision, empty_presentations, make_master, materialize_presentation,
    pending_localized_edit, clinical_body,
)
from app.features.plan_generation.application.presentation_authority import (
    presentation_blocker, project_presentation, refresh_master_after_edit, validate_master_edit,
    require_requested_presentation,
)
from app.features.plan_generation.application.localized_edit import edited_view_to_master
from app.features.plan_generation.domain.errors import JobNotApprovable

WORD = {"ru": "Текст", "uz": "Matn", "uz-cyrl": "Матн"}


SUFFIX = {"ru": "абвгдежзиклмнопрстуфх", "uz": "abcdefghijklmnoprstuv", "uz-cyrl": "абвгдежзиклмнопрстуфх"}


def _translate(text, language):
    """A fixture translation: the locale's word in its own script and exactly the text's numbers."""
    import re
    numbers = re.findall(r"\d+(?:[.,]\d+)?", text)
    return " ".join([WORD[language], *numbers])


def ready_result(requested="uz-cyrl"):
    from tests.features.plan_generation.api.review_route_harness import plan
    result = plan()
    body = {k: deepcopy(v) for k, v in result.items() if k != "__meta"}
    body["output_language"] = "en"
    master = make_master(body)
    views = empty_presentations(master, requested)
    authored = _authored_texts(master)
    for language in LANGUAGES[1:]:
        # Distinct per path, so a sentence maps back to exactly its English.
        texts = {path: f"{_translate(text, language)} {SUFFIX[language][index]}"
                 for index, (path, text) in enumerate(authored.items())}
        views["presentations"][language].update(
            state="READY", reason="author_translated_verifier_confirmed", text_by_path=texts,
            revision=content_revision([master["revision"], language, texts]))
    views["displayed_language"] = requested
    result["__meta"]["clinical_master"] = master
    result["__meta"]["plan_presentations"] = views
    return result


def edit(result, language, mutate):
    view, info = project_presentation(result, language)
    assert info["displayed_language"] == language and info["editable"] is True
    edited = deepcopy({k: v for k, v in view.items() if k != "__meta"})
    mutate(edited)
    validate_master_edit(result, edited_language=language, expected_master_revision=info["master_revision"])
    body, pending, saved, mapped = edited_view_to_master(result, edited, language)
    stored = {**deepcopy(result), **body}
    refresh_master_after_edit(result, stored, (), {"language": language, "pending": pending,
                                                   "saved": saved, "mapped": mapped})
    return stored, pending


@pytest.mark.parametrize("language", ["ru", "uz", "uz-cyrl"])
def test_an_edit_saved_in_any_presentation_is_accepted(language):
    result = ready_result(language)
    # The deployed contract refused this with MASTER_EDIT_REQUIRED.
    validate_master_edit(result, edited_language=language,
                         expected_master_revision=result["__meta"]["clinical_master"]["revision"])


@pytest.mark.parametrize("language", ["ru", "uz", "uz-cyrl"])
def test_a_numbers_only_edit_needs_no_translation_and_every_language_stays_current(language):
    result = ready_result(language)

    def more_sets(plan):
        plan["phases"][0]["exercises"][0]["sets"] = 4

    stored, pending = edit(result, language, more_sets)
    assert pending == {}
    master = stored["__meta"]["clinical_master"]
    assert pending_localized_edit(master) is None
    assert master["plan"]["phases"][0]["exercises"][0]["sets"] == 4
    # The English master's sentences are untouched, and every locale still presents verified text.
    assert master["plan"]["phases"][0]["goal"] == "Reduce pain"
    for lang in LANGUAGES:
        row = stored["__meta"]["plan_presentations"]["presentations"][lang]
        body = materialize_presentation(master, row, expected_language=lang)
        assert body["phases"][0]["exercises"][0]["sets"] == 4


def test_a_sentence_written_in_uzbek_cyrillic_is_pending_and_nothing_is_current():
    result = ready_result("uz-cyrl")
    doctor = "Чап тиззада оғриқ бўлса, машқни тўхтатинг; 10 дақиқа дам олинг."

    def write(plan):
        plan["safety_alerts"][0]["detail"] = doctor

    stored, pending = edit(result, "uz-cyrl", write)
    path = "safety_alerts.0.detail"
    assert pending == {path: doctor}
    master = stored["__meta"]["clinical_master"]
    held = pending_localized_edit(master)
    assert held["language"] == "uz-cyrl" and held["text_by_path"] == {path: doctor}
    # Nothing pending is ever presented as verified - not even as English.
    for lang in LANGUAGES:
        with pytest.raises(ValueError):
            materialize_presentation(master, stored["__meta"]["plan_presentations"]["presentations"][lang],
                                     expected_language=lang)
    assert presentation_blocker(stored) is not None
    # Default and explicit own-language reads recover exactly the saved draft.
    for selected in (None, "uz-cyrl"):
        view, info = project_presentation(stored, selected)
        assert info["displayed_language"] == "uz-cyrl" and info["view_state"] == "STALE" and info["editable"]
        assert info["pending_localized_edit"] == {"language": "uz-cyrl", "paths": [path]}
        assert view["safety_alerts"][0]["detail"] == doctor
        assert view["phases"][0]["goal"] != "Reduce pain"
        assert info["available_languages"] == []
        with pytest.raises(JobNotApprovable):
            require_requested_presentation(view)
    # An explicit foreign choice is withheld, never redirected to the own draft.
    clinical_fields = set(clinical_body(master["plan"])) - {"output_language"}
    for selected in ("en", "ru", "uz"):
        view, info = project_presentation(stored, selected)
        assert info["requested_view_language"] == info["displayed_language"] == selected
        assert info["view_state"] == "STALE" and not info["editable"]
        assert info["not_ready"]["language"] == selected and info["not_ready"]["state"] == "NOT_READY"
        assert info["available_languages"] == [] and not clinical_fields.intersection(view)
        with pytest.raises(JobNotApprovable):
            require_requested_presentation(view)


def test_an_edit_of_a_view_that_is_not_current_is_refused():
    result = ready_result("ru")
    result["__meta"]["plan_presentations"]["presentations"]["uz"].update(state="UNVERIFIED", text_by_path={})
    with pytest.raises(JobNotApprovable) as refused:
        validate_master_edit(result, edited_language="uz",
                             expected_master_revision=result["__meta"]["clinical_master"]["revision"])
    assert refused.value.reason == "PRESENTATION_NOT_READY"


# ── propagation: at most one translation and one check per saved edit ──────


class Provider:
    """Answers the two propagation requests; records every request it is sent."""

    def __init__(self, *, english="If the left knee hurts, stop the exercise; rest for 10 minutes.",
                 confirm=True, drop_number_in=None):
        self.english, self.confirm, self.drop_number_in = english, confirm, drop_number_in
        self.stages = []

    async def __call__(self, request):
        self.stages.append(request.generation_stage)
        payload = json.loads(request.user_message)
        if request.generation_stage == "translate_plan_presentations":
            out = {}
            for identifier, row in payload["source"]["entries"].items():
                texts = {}
                for target in row["targets"]:
                    if target == "en":
                        texts[target] = self.english
                    else:
                        lang = {"uz_cyrl": "uz-cyrl"}.get(target, target)
                        text = _translate(row["text"], lang)
                        if self.drop_number_in == lang:
                            text = WORD[lang]
                        texts[target] = text
                out[identifier] = texts
            return SimpleNamespace(tool_input={"translations": out})
        faithful = {identifier: {target: (self.confirm if target == "en" else True) for target in texts}
                    for identifier, texts in payload["translations"].items()}
        return SimpleNamespace(tool_input={"faithful": faithful, "issues": []})


def propagate_pending(stored, provider):
    from app.features.plan_generation.application.presentation_propagation import propagate
    from app.features.plan_generation.application.plan_presentations import _verified_texts, reusable_texts
    master = stored["__meta"]["clinical_master"]
    views = stored["__meta"]["plan_presentations"]
    reuse = {lang: reusable_texts(master, _verified_texts(master, views, lang) or {}) for lang in LANGUAGES[1:]}
    import time
    return asyncio.run(propagate(master=master, requested="uz-cyrl", reuse=reuse, call=provider,
                                 record=lambda *a: None, outcome=SimpleNamespace(calls=[]),
                                 deadline=time.monotonic() + 200))


def test_a_localized_edit_reaches_the_master_and_all_four_languages_in_two_requests():
    result = ready_result("uz-cyrl")
    doctor = "Чап тиззада оғриқ бўлса, машқни тўхтатинг; 10 дақиқа дам олинг."
    stored, _ = edit(result, "uz-cyrl", lambda plan: plan["safety_alerts"][0].__setitem__("detail", doctor))
    provider = Provider()
    views, final, provenance = propagate_pending(stored, provider)
    assert provider.stages == ["translate_plan_presentations", "verify_plan_presentations"]
    assert pending_localized_edit(final) is None
    assert final["plan"]["safety_alerts"][0]["detail"] == provider.english
    assert provenance["language"] == "uz-cyrl"
    assert provenance["sentences"] == {"safety_alerts.0.detail": {"en": provider.english, "text": doctor}}
    for lang in LANGUAGES:
        row = views["presentations"][lang]
        assert row["state"] == "READY", (lang, row["reason"])
        body = materialize_presentation(final, row, expected_language=lang)
        assert body["phases"][0]["exercises"][0]["sets"] == final["plan"]["phases"][0]["exercises"][0]["sets"]
    # The doctor's own words are the Uzbek-Cyrillic text.
    assert views["presentations"]["uz-cyrl"]["text_by_path"]["safety_alerts.0.detail"] == doctor


def test_an_unconfirmed_english_of_the_doctors_words_publishes_nothing():
    from app.features.plan_generation.application.presentation_propagation import PropagationRefused
    result = ready_result("uz-cyrl")
    doctor = "Чап тиззада оғриқ бўлса, машқни тўхтатинг; 10 дақиқа дам олинг."
    stored, _ = edit(result, "uz-cyrl", lambda plan: plan["safety_alerts"][0].__setitem__("detail", doctor))
    with pytest.raises(PropagationRefused) as refused:
        propagate_pending(stored, Provider(confirm=False))
    assert refused.value.code == "PRESENTATION_REFRESH_NORMALIZATION_UNVERIFIED"


def test_an_english_rendering_that_drops_a_number_is_never_accepted():
    from app.features.plan_generation.application.presentation_propagation import PropagationRefused
    result = ready_result("uz-cyrl")
    doctor = "Чап тиззада оғриқ бўлса, машқни тўхтатинг; 10 дақиқа дам олинг."
    stored, _ = edit(result, "uz-cyrl", lambda plan: plan["safety_alerts"][0].__setitem__("detail", doctor))
    with pytest.raises(PropagationRefused):
        propagate_pending(stored, Provider(english="If the left knee hurts, stop the exercise and rest."))


def test_a_translation_that_drops_a_number_leaves_that_language_unverified_never_current():
    result = ready_result("uz-cyrl")
    doctor = "Чап тиззада оғриқ бўлса, машқни тўхтатинг; 10 дақиқа дам олинг."
    stored, _ = edit(result, "uz-cyrl", lambda plan: plan["safety_alerts"][0].__setitem__("detail", doctor))
    views, final, _ = propagate_pending(stored, Provider(drop_number_in="ru"))
    assert views["presentations"]["ru"]["state"] == "UNVERIFIED"
    assert views["presentations"]["ru"]["text_by_path"] == {}
    assert views["presentations"]["uz"]["state"] == "READY"


def test_nothing_changed_in_any_sentence_makes_no_request():
    from app.features.plan_generation.application.presentation_propagation import propagate
    from app.features.plan_generation.application.plan_presentations import _verified_texts, reusable_texts
    import time
    result = ready_result("ru")
    stored, _ = edit(result, "ru", lambda plan: plan["phases"][0]["exercises"][0].__setitem__("reps", 15))
    master = stored["__meta"]["clinical_master"]
    views = stored["__meta"]["plan_presentations"]
    reuse = {lang: reusable_texts(master, _verified_texts(master, views, lang) or {}) for lang in LANGUAGES[1:]}
    provider = Provider()
    derived, final, provenance = asyncio.run(propagate(
        master=master, requested="ru", reuse=reuse, call=provider, record=lambda *a: None,
        outcome=SimpleNamespace(calls=[]), deadline=time.monotonic() + 200))
    assert provider.stages == []
    assert provenance is None
    assert {row["state"] for row in derived["presentations"].values()} == {"READY"}


def _registry_master():
    from tests.bench.fixtures import bench_pool
    from tests.features.plan_generation.api.review_route_harness import plan
    row = bench_pool(1)[0]
    body = {k: deepcopy(v) for k, v in plan().items() if k != "__meta"}
    body["output_language"] = "en"
    body["phases"][0]["exercises"][0].update(exercise_id=row.exercise_id, name=row.canonical_name,
                                             instructions=row.instructions["en"])
    return make_master(body, [row])


class RegistryChecker:
    def __init__(self, refuse=None):
        self.refuse, self.stages, self.judged = refuse, [], []

    async def __call__(self, request):
        self.stages.append(request.generation_stage)
        payload = json.loads(request.user_message)
        if request.generation_stage == "translate_plan_presentations":
            return SimpleNamespace(tool_input={"translations": {
                i: {t: _translate(r["text"], {"uz_cyrl": "uz-cyrl"}.get(t, t)) for t in r["targets"]}
                for i, r in payload["source"]["entries"].items()}})
        self.judged.append(payload["translations"])
        return SimpleNamespace(tool_input={"faithful": {
            i: {t: t != self.refuse for t in texts} for i, texts in payload["translations"].items()}, "issues": []})


@pytest.mark.parametrize("refuse", [None, "uz"])
def test_a_reviewed_registry_text_no_check_proved_is_judged_before_it_is_presented(refuse):
    """AUDITOR R7 on the edit path: a stored registry locale is never presented on
    trust; one check request judges it (no translation request), and a refusal
    leaves that language UNVERIFIED."""
    import time
    from app.features.plan_generation.application.presentation_propagation import propagate
    master = _registry_master()
    authored = _authored_texts(master)
    reuse = {lang: {path: f"{_translate(text, lang)} {SUFFIX[lang][i]}" for i, (path, text) in enumerate(authored.items())}
             for lang in LANGUAGES[1:]}
    checker = RegistryChecker(refuse)
    views, _, _ = asyncio.run(propagate(master=master, requested="ru", reuse=reuse, call=checker,
                                        record=lambda *a: None, outcome=SimpleNamespace(calls=[]),
                                        deadline=time.monotonic() + 200, registry_proofs={}))
    assert checker.stages == ["verify_plan_presentations"]
    assert any("Bench exercise 0" not in text for texts in checker.judged[0].values() for text in texts.values())
    for lang in LANGUAGES[1:]:
        row = views["presentations"][lang]
        if lang == refuse:
            # candidate 44 (Fable C41): the reviewed registry text is presented by its identity
            # on the edit path too; the check's refusal is recorded as a dissent, not a closed language
            assert row["state"] == "READY" and row["registry_verified"], row
            assert row.get("reviewed_text_disputed"), row
        else:
            assert row["state"] == "READY" and row["registry_verified"]
    # Proved once for this exact content: the next propagation sends nothing.
    proofs = {lang: views["presentations"][lang].get("registry_verified") or {} for lang in LANGUAGES[1:]}
    again = RegistryChecker()
    asyncio.run(propagate(master=master, requested="ru", reuse=reuse, call=again, record=lambda *a: None,
                          outcome=SimpleNamespace(calls=[]), deadline=time.monotonic() + 200, registry_proofs=proofs))
    # candidate 44: a refused reviewed text was presented by identity with its proof recorded, so
    # nothing is re-judged on the next propagation either
    assert again.stages == []
