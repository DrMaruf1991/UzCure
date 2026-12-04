"""Part N4 multilingual safety matrix on the three-call contract (ported 2026-10-09).

Source: tests/unit/test_multilingual_safety_matrix.py as of b3c9d0c (commits 186445b,
43189a6, 01f5932, f83256e, 8eb8bcc, b3c9d0c; branch claude/mlarch-wip-on-22fe3da),
written against the retired translation calls (build_presentations). Under the
owner's three-call contract (2026-10-09) AUTHOR writes the four languages and VERIFY
judges their equivalence, so a generation's presentations are
derive_presentations(master, pairs=AUTHOR's texts, fidelity=VERIFY's verdicts): the
provider double of the original is replaced by exactly those two inputs and every
assertion about what may be presented is kept. A doctor-edit refresh still sends one
translation and one check request (presentation_propagation); its double answers
that wire format.

Every fixture text here is synthetic test copy, not clinical content. A sentence the
table lacks is answered with the English source unchanged, which is exactly the
silent-English-fallback shape these tests exist to refuse.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
import time
from types import SimpleNamespace

import pytest

from app.core.exercise_locale import stored_instruction
from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.registry_assets import missing_registry_assets

LOCALES = p.LANGUAGES[1:]
_WIRE = {"en": "en", "ru": "ru", "uz": "uz", "uz-cyrl": "uz_cyrl"}
_BACK = {wire: lang for lang, wire in _WIRE.items()}


def _not_ready_core(value):
    """The four classic not_ready keys; c635379/ecfa0d1 added the B2 sentences, attestation_pending and
    last_attestation, checked for their types (Fable audit 8: the exact-dict asserts were their victims)."""
    assert isinstance(value.get("sentences"), list) and isinstance(value.get("attestation_pending"), bool)
    assert "last_attestation" in value
    return {key: value[key] for key in ("state", "language", "view_state", "reason")}


def _translator(table, *, faithful=True, seen=None):
    """The doctor-edit refresh's provider double (presentation_propagation wire
    format): translations come only from `table[lang][english]`."""

    async def call(request):
        payload = json.loads(request.user_message)
        if seen is not None:
            seen.append(request)
        if request.tool_name == p.TRANSLATE_STAGE:
            return SimpleNamespace(tool_input={"translations": {
                key: {wire: table.get(_BACK[wire], {}).get(entry["text"], entry["text"])
                      for wire in entry["targets"]}
                for key, entry in payload["source"]["entries"].items()}})
        return SimpleNamespace(tool_input={"faithful": {
            key: {wire: faithful for wire in entry["targets"]} for key, entry in payload["source"]["entries"].items()},
            "issues": []})

    return call


def _derive(master, table, *, verdict, requested="ru", validate_body=None):
    """AUTHOR's four-language texts (from `table`; the English when the table lacks
    the sentence) and VERIFY's verdicts (`verdict(english, lang)`: True, False, or
    None for no verdict at all) -> the presentations. No request is made."""
    pairs, fidelity = {}, {}
    for english in p._authored_texts(master).values():
        pairs.setdefault(english, {}).update(
            {lang: table.get(lang, {}).get(english, english) for lang in LOCALES})
        for lang in LOCALES:
            given = verdict(english, lang)
            if given is not None:
                fidelity.setdefault(english, {})[lang] = given
    for english, texts in p.registry_presentation_pairs(master.get("registry_text_bindings") or {}).items():
        pairs.setdefault(english, {}).update(texts)
        for lang in texts:
            fidelity.setdefault(english, {})[lang] = True
    return p.derive_presentations(master=master, requested=requested, pairs=pairs, fidelity=fidelity,
                                  validate_body=validate_body)


def _build(master, table, *, faithful=True, requested="ru", validate_body=None, seen=None):
    return _derive(master, table, verdict=lambda english, lang: faithful, requested=requested,
                   validate_body=validate_body)


def _build_rejecting(master, table, *, lang, path, requested="ru", validate_body=None):
    """VERIFY reports a changed clinical meaning for exactly one path in one locale."""
    rejected = p._authored_texts(master)[path]
    return _derive(master, table, verdict=lambda english, each: not (each == lang and english == rejected),
                   requested=requested, validate_body=validate_body)


INSTRUCTION = "Keep the left knee straight and do not bend it past ninety degrees."
PLAN = {"phases": [{"exercises": [{"exercise_id": None, "need_id": "knee", "sets": 2, "reps": 8,
                                   "laterality": "left", "instructions": INSTRUCTION}]}]}
TRANSLATED = {
    "ru": {INSTRUCTION: "Держите левое колено прямым и не сгибайте его больше чем на девяносто градусов."},
    "uz": {INSTRUCTION: "Chap tizzani tekis tuting va uni toʻqson darajadan ortiq bukmang."},
    "uz-cyrl": {INSTRUCTION: "Чап тиззани текис тутинг ва уни тўқсон даражадан ортиқ букманг."},
}


@pytest.mark.parametrize("lang", LOCALES)
def test_an_english_copy_accepted_by_the_verifier_is_never_a_ready_locale(lang):
    """N4 missing instructions / W4 no silent English fallback.

    The verifier is an LLM; when it accepts an unchanged English sentence as the
    locale's translation, the deterministic contract must still refuse it."""
    master = p.make_master(PLAN)
    table = {other: TRANSLATED[other] for other in LOCALES if other != lang}
    views = _build(master, table, faithful=True)
    row = views["presentations"][lang]
    assert row["state"] != "READY"
    assert row["text_by_path"] == {}
    # The other locales, correctly translated, are unaffected.
    for other in LOCALES:
        if other != lang:
            assert views["presentations"][other]["state"] == "READY"


@pytest.mark.parametrize("lang", LOCALES)
def test_a_stored_ready_row_holding_the_english_source_is_not_deliverable(lang):
    """The same invariant at the delivery boundary: a stored row (historical,
    reused or tampered) whose text is the English source never materializes."""
    master = p.make_master(PLAN)
    texts = {"phases.0.exercises.0.instructions": INSTRUCTION}
    row = {"language": lang, "state": "READY", "master_revision": master["revision"],
           "revision": p.content_revision([master["revision"], lang, texts]),
           "text_by_path": texts, "reason": "independently_verified"}
    with pytest.raises(ValueError):
        p.materialize_presentation(master, row, expected_language=lang)


def test_a_declared_published_name_kept_in_its_original_form_is_still_a_translation():
    """Both directions: identity is refused only for undeclared prose, so a
    declared published name or a code kept in its original form still presents."""
    plan = {"phases": [{"exercises": [{"exercise_id": None, "need_id": "balance", "sets": 1, "reps": 1,
                                       "instructions": INSTRUCTION, "notes": "Berg Balance Scale"}]}],
            "reassessment": ["SpO2"], "untranslated_terms": ["Berg Balance Scale"]}
    master = p.make_master(plan)
    views = _build(master, TRANSLATED)
    for lang in LOCALES:
        assert views["presentations"][lang]["state"] == "READY", lang
        body = p.materialize_presentation(master, views["presentations"][lang], expected_language=lang)
        assert body["phases"][0]["exercises"][0]["notes"] == "Berg Balance Scale"
        assert body["reassessment"] == ["SpO2"]


# --- H1: a stored registry locale is a localization only if it is one ---------

def _registry_row(**instructions):
    english = "Sit tall and straighten the knee slowly."
    texts = {"en": english, "ru": "Сядьте прямо и медленно выпрямите колено.",
             "uz-Latn": "Tik oʻtiring va tizzani sekin toʻgʻrilang.",
             "uz-Cyrl": "Тик ўтиринг ва тиззани секин тўғриланг."}
    texts.update(instructions)
    return SimpleNamespace(exercise_id="EX-1", registry_content_sha256="a" * 64, canonical_name="Knee extension",
                           display_name_en="Knee extension", display_name_ru="Разгибание колена",
                           display_name_uz_latn="Tizzani yozish", display_name_uz_cyrl="Тиззани ёзиш",
                           instructions=texts, video_status="not_required")


BAD_STORED = [
    pytest.param("ru", "ru", "Sit tall and straighten the knee slowly.", id="ru-english-copy"),
    pytest.param("uz-Latn", "uz", "Sit tall and straighten the knee slowly.", id="uz-latn-english-copy"),
    pytest.param("uz-Cyrl", "uz-cyrl", "Sit tall and straighten the knee slowly.", id="uz-cyrl-english-copy"),
    pytest.param("uz-Cyrl", "uz-cyrl", "Tik oʻtiring va tizzani sekin toʻgʻrilang.", id="uz-cyrl-latin-script"),
    pytest.param("uz-Latn", "uz", "Тик ўтиринг ва тиззани секин тўғриланг.", id="uz-latn-cyrillic-script"),
    pytest.param("ru", "ru", "Сядьте прямо �� медленно выпрямите колено.", id="ru-replacement-characters"),
]


@pytest.mark.parametrize("locale,lang,text", BAD_STORED)
def test_a_stored_registry_instruction_that_is_not_a_localization_is_missing(locale, lang, text):
    """N2: a translation row being present is not a translation. Names already
    pass this structural contract (registry_naming); instructions must too."""
    row = _registry_row(**{locale: text})
    assert stored_instruction(row.instructions, lang) is None
    plan = {"phases": [{"exercises": [{"exercise_id": "EX-1", "need_id": "knee", "sets": 1, "reps": 10,
                                       "name": "Knee extension", "instructions": row.instructions["en"]}]}]}
    master = p.make_master(plan, [row])
    views = _build(master, {})
    assert views["presentations"][lang]["state"] == "MISSING"
    assert views["presentations"][lang]["reason"] == "registry_locale_unavailable"
    # The gap is routed to retrieval of exactly that missing instruction.
    gaps = missing_registry_assets(plan, {"EX-1": row})
    assert [(g["asset_type"], g["language"]) for g in gaps] == [("instruction", locale)]


def test_every_reviewed_catalogue_instruction_remains_a_localization():
    """Both directions on real data: the contract refuses none of the 2,461
    reviewed four-language catalogue instructions."""
    from app.core.exercise_text_catalogue import reviewed_exercise_text

    refused = [(eid, lang) for eid, fields in reviewed_exercise_text().items()
               for lang in ("en", "ru", "uz", "uz-cyrl")
               if stored_instruction(fields["instructions"], lang) is None]
    assert refused == []


# --- H3: a long faithful Russian presentation is not refused ------------------

def _full_plan(goal_text):
    from tests.features.plan_generation.api.review_route_harness import plan
    body = {k: v for k, v in plan().items() if k != "__meta"}
    body["output_language"] = "en"
    # As every generated master carries it: pipeline/plan_metadata.py derives
    # duration_days from the English span before the master is made.
    body["phases"][0]["duration_days"] = 28
    body["goals"] = [{"text": goal_text, "kind": "primary"}]
    return body


def test_a_long_russian_goal_within_the_english_authoring_bound_is_presented_untruncated():
    """N4 long Russian text. The reviewed catalogue measures Russian longer than
    English in 75% of instructions (median 1.059x, max 2.268x), so an English
    goal inside the 500-character authoring bound can need more in Russian."""
    clause = "Walk to the kitchen and back with the frame, resting when needed. "
    english = (clause * 7).strip()
    assert len(english) <= 500
    ru_clause = "Ходите до кухни и обратно с ходунками, при необходимости делая паузы для отдыха. "
    russian = (ru_clause * 7).strip()
    assert len(russian) > 500
    body = _full_plan(english)
    master = p.make_master(body)
    authored = p._authored_texts(master)
    table = {lang: {} for lang in LOCALES}
    from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation
    for text in authored.values():
        for lang in LOCALES:
            table[lang][text] = fixture_translation(text, lang)
    table["ru"][english] = russian
    views = _build(master, table, validate_body=p.valid_final_presentation_body)
    row = views["presentations"]["ru"]
    assert row["state"] == "READY", row["reason"]
    presented = p.materialize_presentation(master, row, expected_language="ru")
    assert presented["goals"][0]["text"] == russian


# --- H4: N3 English-master propagation reuses unaffected verified text --------

def _versioned_result():
    from tests.features.plan_generation.api.review_route_harness import plan
    result = plan()
    result["phases"][0]["exercises"][0]["instructions"] = INSTRUCTION
    # As every generated master carries it: pipeline/plan_metadata.py derives
    # duration_days from the English span before the master is made.
    result["phases"][0]["duration_days"] = 28
    body = {k: deepcopy(v) for k, v in result.items() if k != "__meta"}
    body["output_language"] = "en"
    master = p.make_master(body)
    table = {lang: {} for lang in LOCALES}
    from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation
    for text in p._authored_texts(master).values():
        for lang in LOCALES:
            table[lang][text] = fixture_translation(text, lang)
    views = _build(master, table, validate_body=p.valid_final_presentation_body)
    assert all(views["presentations"][lang]["state"] == "READY" for lang in LOCALES)
    result["__meta"]["artifact"] = {"clinical_master": master, "plan_presentations": views}
    return result, table


def test_a_structured_only_master_edit_keeps_every_verified_presentation_without_a_call():
    """N3.2-N3.5: a dose change alters no presented sentence, so no locale is
    affected; each stays READY on the NEW revision with its verified text."""
    from app.features.plan_generation.application.presentation_authority import (
        refresh_master_after_edit, project_presentation,
    )
    before, _ = _versioned_result()
    old = before["__meta"]["artifact"]
    edited = deepcopy(before)
    edited["phases"][0]["exercises"][0]["sets"] = 4
    refresh_master_after_edit(before, edited)
    current = edited["__meta"]["clinical_master"]
    views = edited["__meta"]["plan_presentations"]
    assert current["revision"] != old["clinical_master"]["revision"]
    assert views["master_revision"] == current["revision"]
    for lang in LOCALES:
        row = views["presentations"][lang]
        assert row["state"] == "READY", (lang, row["state"])
        assert row["text_by_path"] == old["plan_presentations"]["presentations"][lang]["text_by_path"]
        body = p.materialize_presentation(current, row, expected_language=lang)
        assert body["phases"][0]["exercises"][0]["sets"] == 4
    projected, info = project_presentation(edited, "uz-cyrl")
    assert info["displayed_language"] == "uz-cyrl"
    assert projected["phases"][0]["exercises"][0]["sets"] == 4


def test_a_one_sentence_master_edit_stales_the_locales_and_refreshes_only_that_sentence():
    """N3.3-N3.6: the changed sentence is affected in every locale (STALE until
    re-verified); the refresh translates and verifies only that sentence."""
    from app.features.plan_generation.application.presentation_authority import refresh_master_after_edit
    from app.features.plan_generation.application.presentation_refresh import refresh_master_presentations

    before, table = _versioned_result()
    edited = deepcopy(before)
    changed = "Keep the left knee straight and do not bend it past sixty degrees."
    edited["phases"][0]["exercises"][0]["instructions"] = changed
    refresh_master_after_edit(before, edited)
    current = edited["__meta"]["clinical_master"]
    stale = edited["__meta"]["plan_presentations"]
    for lang in LOCALES:
        assert stale["presentations"][lang]["state"] == "STALE"
        with pytest.raises(ValueError):
            p.materialize_presentation(current, stale["presentations"][lang], expected_language=lang)
    from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation
    for lang in LOCALES:
        table[lang][changed] = fixture_translation(changed, lang)
    seen = []
    policy = SimpleNamespace(field_classification_map={}, acute_disposition_rules={},
                             classification_of=lambda key: "CLINICAL_REQUIRED",
                             privacy_policy_for=lambda provider: SimpleNamespace(allowed_classifications={"CLINICAL_REQUIRED"}))
    views = asyncio.run(refresh_master_presentations(
        master=current, requested_language="ru", call=_translator(table, seen=seen),
        record=lambda stage, count, response: SimpleNamespace(operation=stage),
        deadline=time.monotonic() + 120, policy=policy, provider="fixture",
        previous_presentations=stale))
    sent = {entry["text"] for request in seen if request.tool_name == p.TRANSLATE_STAGE
            for entry in json.loads(request.user_message)["source"]["entries"].values()}
    assert sent == {changed}
    judged = {entry["text"] for request in seen if request.tool_name == p.VERIFY_STAGE
              for entry in json.loads(request.user_message)["source"]["entries"].values()}
    assert judged == {changed}
    for lang in LOCALES:
        row = views["presentations"][lang]
        assert row["state"] == "READY", (lang, row["reason"])
        body = p.materialize_presentation(current, row, expected_language=lang)
        assert body["phases"][0]["exercises"][0]["instructions"] == table[lang][changed]
        assert body["safety_alerts"][0]["alert"] == table[lang]["Stop if the knee swells"]


# --- N4 guards: one structured plan, four presentations ------------------------

def _rich_master():
    """A production-shaped master: every N4 field class carries authored prose."""
    from tests.features.plan_generation.api.review_route_harness import plan
    body = {k: deepcopy(v) for k, v in plan().items() if k != "__meta"}
    body["output_language"] = "en"
    phase = body["phases"][0]
    phase.update(duration_days=28, progression_criteria="Progress when you walk 20 metres without pain.")
    phase["exercises"][0].update(
        exercise_id=None, need_id="knee", sets=3, reps=12, laterality="left",
        frequency="Twice a day", instructions=INSTRUCTION,
        contraindications="Do not do this exercise if the knee is hot and swollen.",
        progression="Add 2 repetitions each week if pain stays below 3 out of 10.",
        video_url="https://media.example/knee.mp4", has_video=True, media_state="available")
    body["medication_schedule"] = [{
        "time": "after breakfast", "medication": "Drug X", "dose": "5 mg",
        "instructions": "Take with water, not on an empty stomach.", "duration": "14 days",
        "frequency": "Once a day", "dose_times": ["08:00"], "notes": ""}]
    return p.make_master(body)


def _fixture_table(master):
    from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation
    return {lang: {text: fixture_translation(text, lang) for text in p._authored_texts(master).values()}
            for lang in LOCALES}


CLINICAL_PATHS = [
    pytest.param("phases.0.exercises.0.instructions", id="negation-laterality-instruction"),
    pytest.param("phases.0.exercises.0.contraindications", id="contraindication"),
    pytest.param("safety_alerts.0.alert", id="safety-warning"),
    pytest.param("medication_schedule.0.instructions", id="medication-instruction"),
    pytest.param("phases.0.progression_criteria", id="progression-requirement"),
    pytest.param("phases.0.exercises.0.frequency", id="frequency"),
    pytest.param("medication_schedule.0.duration", id="duration"),
    pytest.param("phases.0.exercises.0.name", id="clinical-terminology"),
]


def _assert_explicit_hold_blocks_release(master, views, language, paths):
    from app.features.plan_generation.application.presentation_authority import require_requested_presentation
    from app.features.plan_generation.application.generation_completion import generation_completion
    from app.features.plan_generation.domain.errors import JobNotApprovable

    row = views["presentations"][language]
    assert row["state"] == "READY" and row["reason"] == p.HELD_SENTENCES_REASON
    assert set(row["held_paths"]) == set(paths)
    assert all(detail["problem"] == p.HELD_PROBLEM and detail["text"] == row["text_by_path"][path]
               for path, detail in row["held_paths"].items())
    result = {**deepcopy(master["plan"]), "__meta": {"artifact": {
        "clinical_master": master, "plan_presentations": views}}}
    assert generation_completion(result)["state"] == "incomplete"
    with pytest.raises(JobNotApprovable) as refused:
        require_requested_presentation(result)
    assert refused.value.reason == "PRESENTATION_TEXT_HELD"
    assert refused.value.details == {"language": language, "paths": sorted(paths)}
    return row


@pytest.mark.parametrize("path", CLINICAL_PATHS)
def test_a_verifier_finding_of_changed_meaning_blocks_release_of_that_locale_only(path):
    """Decision 2 makes refused authored text reviewable, explicitly held and unapprovable."""
    from app.features.plan_generation.application.presentation_authority import require_requested_presentation
    from app.features.plan_generation.domain.errors import JobNotApprovable
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter

    master = _rich_master()
    assert path in p._authored_texts(master)
    views = _build_rejecting(master, _fixture_table(master), lang="ru", path=path,
                             validate_body=p.valid_final_presentation_body)
    ru = _assert_explicit_hold_blocks_release(master, views, "ru", [path])
    assert views["displayed_language"] == "ru"
    assert p.materialize_presentation(master, ru, expected_language="ru")
    assert all(views["presentations"][lang]["state"] == "READY" for lang in ("uz", "uz-cyrl"))
    result = {**deepcopy(master["plan"]), "__meta": {"artifact": {"clinical_master": master, "plan_presentations": views}}}
    with pytest.raises(JobNotApprovable) as refusal:
        require_requested_presentation(result)
    assert refusal.value.reason == "PRESENTATION_TEXT_HELD"
    with pytest.raises(JobNotApprovable):
        SqlPlanWriter(None)._write_sync(job_id="meaning-changed", doctor_id=7, clinic_id=11,
                                        result_json=result, approved_by_id=7)


@pytest.mark.parametrize("path,english,drifted", [
    pytest.param("phases.0.exercises.0.progression", "2", "3", id="dosage-repetitions"),
    pytest.param("medication_schedule.0.duration", "14", "21", id="duration-days"),
    pytest.param("phases.0.progression_criteria", "20", "200", id="distance-units"),
])
def test_a_changed_number_is_refused_even_when_the_verifier_accepts_it(path, english, drifted):
    """Dosage, units, frequency and duration numbers are checked deterministically
    by value; an accepting verifier cannot make a drifted number READY."""
    master = _rich_master()
    table = _fixture_table(master)
    source = p._authored_texts(master)[path]
    assert english in table["ru"][source]
    table["ru"][source] = table["ru"][source].replace(english, drifted, 1)
    views = _build(master, table, faithful=True, validate_body=p.valid_final_presentation_body)
    assert views["presentations"]["ru"]["state"] == "UNVERIFIED"
    assert views["presentations"]["ru"]["text_by_path"] == {}


def _leaves(body):
    flat = {}

    def walk(value, path):
        if isinstance(value, dict):
            for key, child in value.items():
                walk(child, f"{path}.{key}" if path else key)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f"{path}.{index}")
        else:
            flat[path] = value

    walk(body, "")
    return flat


def test_shared_structured_fields_are_identical_in_all_four_presentations():
    """N1/W4: exercise ID, sets/reps, dose, units, dose times, laterality,
    video binding and media state come from the one master; only presented
    prose differs, and in a translated locale none of it is the English."""
    master = _rich_master()
    views = _build(master, _fixture_table(master), validate_body=p.valid_final_presentation_body)
    prose = set(p.presentation_texts(master["plan"]))
    authored = p._authored_texts(master)
    shared = {path: value for path, value in _leaves(master["plan"]).items() if path not in prose}
    for key in ("phases.0.exercises.0.sets", "phases.0.exercises.0.reps", "phases.0.exercises.0.laterality",
                "phases.0.exercises.0.video_url", "phases.0.exercises.0.media_state", "phases.0.duration_days",
                "medication_schedule.0.dose", "medication_schedule.0.dose_times.0", "medication_schedule.0.medication"):
        assert key in shared, key
    for lang in p.LANGUAGES:
        row = views["presentations"][lang]
        assert row["state"] == "READY", (lang, row["reason"])
        leaves = _leaves(p.materialize_presentation(master, row, expected_language=lang))
        assert {path: value for path, value in leaves.items() if path not in prose} == shared, lang
        if lang != "en":
            assert all(leaves[path] != english for path, english in authored.items()), lang


@pytest.mark.parametrize("path,value", [
    ("phases.0.exercises.0.sets", "4"), ("phases.0.exercises.0.laterality", "right"),
    ("medication_schedule.0.dose", "50 mg"), ("phases.0.exercises.0.video_url", "https://other.example/x.mp4"),
])
def test_a_stored_presentation_cannot_carry_a_structured_value(path, value):
    master = _rich_master()
    views = _build(master, _fixture_table(master))
    row = deepcopy(views["presentations"]["uz-cyrl"])
    assert row["state"] == "READY"
    row["text_by_path"][path] = value
    row["revision"] = p.content_revision([master["revision"], "uz-cyrl", row["text_by_path"]])
    with pytest.raises(ValueError, match="coverage mismatch"):
        p.materialize_presentation(master, row, expected_language="uz-cyrl")


@pytest.mark.parametrize("lang,text", [
    pytest.param("uz-cyrl", "Chap tizzani tekis tuting va uni toʻqson darajadan ortiq bukmang.", id="uz-cyrl-in-latin"),
    pytest.param("ru", "Chap tizzani tekis tuting va uni toʻqson darajadan ortiq bukmang.", id="ru-in-latin"),
    pytest.param("uz", "Чап тиззани текис тутинг ва уни тўқсон даражадан ортиқ букманг.", id="uz-latn-in-cyrillic"),
])
def test_a_presentation_in_the_other_script_is_never_ready(lang, text):
    """UTF-8/script handling: Uzbek Cyrillic vs Latin and Russian Cyrillic are
    checked by Unicode range at the presentation boundary, whatever the verifier says."""
    master = p.make_master(PLAN)
    table = {other: dict(TRANSLATED[other]) for other in LOCALES}
    table[lang][INSTRUCTION] = text
    views = _build(master, table, faithful=True)
    assert views["presentations"][lang]["state"] == "UNVERIFIED"
    texts = {"phases.0.exercises.0.instructions": text}
    row = {"language": lang, "state": "READY", "master_revision": master["revision"],
           "revision": p.content_revision([master["revision"], lang, texts]), "text_by_path": texts}
    with pytest.raises(ValueError, match="script mismatch"):
        p.materialize_presentation(master, row, expected_language=lang)


# --- N4 UTF-8, long Russian, Uzbek Cyrillic API, switching without LLM calls ---

UZ_CYRL = "Чап тиззани текис тутинг ва уни тўқсон даражадан ортиқ букманг; оғриқ ҳолатида тўхтанг."
UZ_LATN = "Chap tizzani tekis tuting va uni toʻqson darajadan ortiq bukmang; ogʻriq holatida toʻxtang."
LONG_RU_UNIT = "Держите левое колено прямым и не сгибайте его больше чем на девяносто градусов; ёмкость, щётка. "


def _api_job(monkeypatch, *, long_text=False):
    """A stored job whose presentations hold Uzbek Cyrillic, Uzbek Latin and
    (optionally very long) Russian text, served through the real read route."""
    from tests.features.plan_generation.api import review_route_harness as harness
    client, factory = harness.build(monkeypatch)
    result = harness.plan()
    english = (INSTRUCTION + " ") * (60 if long_text else 1)
    result["phases"][0]["exercises"][0]["instructions"] = english.strip()
    result["phases"][0]["duration_days"] = 28
    body = {k: deepcopy(v) for k, v in result.items() if k != "__meta"}
    body["output_language"] = "en"
    master = p.make_master(body)
    table = _fixture_table(master)
    source = p._authored_texts(master)["phases.0.exercises.0.instructions"]
    table["ru"][source] = (LONG_RU_UNIT * (60 if long_text else 1)).strip()
    table["uz"][source] = UZ_LATN
    table["uz-cyrl"][source] = UZ_CYRL
    views = _build(master, table, validate_body=p.valid_final_presentation_body)
    assert all(views["presentations"][lang]["state"] == "READY" for lang in LOCALES), views
    result["__meta"]["artifact"] = {"clinical_master": master, "plan_presentations": views}
    harness.add_job(factory, job_id="ml-job", result=result)
    return client, factory, table, source


def test_uzbek_cyrillic_and_latin_text_round_trips_byte_exact_through_the_api(monkeypatch):
    client, _, table, source = _api_job(monkeypatch)
    for lang, expected in (("uz-cyrl", UZ_CYRL), ("uz", UZ_LATN)):
        response = client.get(f"/api/plans/jobs/ml-job?presentation_language={lang}")
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("application/json")
        job = json.loads(response.content.decode("utf-8"))
        info = job["result"]["__meta"]["presentation"]
        assert info["displayed_language"] == info["requested_view_language"] == lang
        assert job["result"]["phases"][0]["exercises"][0]["instructions"] == expected
        assert job["result"]["phases"][0]["exercises"][0]["sets"] == 3


def test_long_russian_text_is_served_untruncated(monkeypatch):
    client, _, table, source = _api_job(monkeypatch, long_text=True)
    expected = table["ru"][source]
    assert len(expected) > 5000
    job = client.get("/api/plans/jobs/ml-job?presentation_language=ru").json()
    assert job["result"]["__meta"]["presentation"]["displayed_language"] == "ru"
    assert job["result"]["phases"][0]["exercises"][0]["instructions"] == expected


@pytest.mark.parametrize("code", ["xx", "uz-latn-cyrl", "uz-Arab"])
def test_an_unknown_presentation_language_is_refused_never_defaulted(monkeypatch, code):
    client, *_ = _api_job(monkeypatch)
    assert client.get(f"/api/plans/jobs/ml-job?presentation_language={code}").status_code == 422


@pytest.mark.parametrize(("code", "canonical"), [("english", "en"), ("uz-Cyrl", "uz-cyrl"), ("uz-Latn", "uz")])
def test_a_named_language_is_served_as_itself_never_defaulted(monkeypatch, code, canonical):
    """REWRITTEN for root NEW-3 (staging 2026-10-11, scratchpad/staging-probes/NEW-3/before.txt:
    `?presentation_language=uz-Cyrl` and `=uz-Latn` answered 422 while submit accepted them).
    This test listed "english" as unknown, pinning the read route's private Literal against
    PlanLanguage, which submit already folds ("english" -> en). The guard it protects stays:
    a tag that names no language is refused above, and a named one is served as exactly that
    language, never a default."""
    client, *_ = _api_job(monkeypatch)
    read = client.get(f"/api/plans/jobs/ml-job?presentation_language={code}")
    assert read.status_code == 200, read.text
    assert read.json()["result"]["__meta"]["presentation"]["requested_view_language"] == canonical


def test_language_switching_issues_no_generation_or_provider_call(monkeypatch):
    """W4: switching languages reads the persisted presentations only."""
    from app.features.plan_generation.infrastructure import llm_factory
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_job import PlanGenerationJob

    client, factory, *_ = _api_job(monkeypatch)
    attempts = []

    def forbidden(*args, **kwargs):
        attempts.append(args)
        raise AssertionError("a language switch must not build a provider")

    monkeypatch.setattr(llm_factory, "build_llm_provider", forbidden)
    scheduled = []
    monkeypatch.setattr("app.features.plan_generation.api.routes.schedule_job",
                        lambda *args, **kwargs: scheduled.append(args))
    with factory() as db:
        before = deepcopy(db.query(PlanGenerationJob).filter_by(id="ml-job").one().result_json)
    shown = []
    for lang in ("ru", "uz", "uz-cyrl", "en", "ru"):
        response = client.get(f"/api/plans/jobs/ml-job?presentation_language={lang}")
        assert response.status_code == 200, response.text
        shown.append(response.json()["result"]["__meta"]["presentation"]["displayed_language"])
    assert shown == ["ru", "uz", "uz-cyrl", "en", "ru"]
    assert attempts == [] and scheduled == []
    with factory() as db:
        assert db.query(PlanGenerationCall).count() == 0
        assert db.query(PlanGenerationJob).filter_by(id="ml-job").one().result_json == before


def test_an_english_paraphrase_in_uzbek_latin_is_the_verifiers_judgement_and_blocks_release():
    """Disclosed limit, owner layer named. Uzbek Latin and English share one
    script, so English that is NOT byte-identical to its source has no
    structural signal; deciding which language a Latin sentence is in needs a
    language judgement, which the owner assigns to the Verify stage (no word
    list, no detector: language_check.py, owner spec 2026-10-04). This proves
    the verifier's finding is honoured: the locale is withheld, nothing else."""
    master = p.make_master(PLAN)
    paraphrase = "Keep your left knee straight; never bend it beyond ninety degrees."
    table = {lang: dict(TRANSLATED[lang]) for lang in LOCALES}
    table["uz"][INSTRUCTION] = paraphrase
    assert not p.untranslated_copy(INSTRUCTION, paraphrase, (), "uz")
    assert not p.wrong_script(INSTRUCTION, paraphrase, "uz")
    views = _build_rejecting(master, table, lang="uz", path="phases.0.exercises.0.instructions", requested="uz")
    _assert_explicit_hold_blocks_release(master, views, "uz", ["phases.0.exercises.0.instructions"])
    assert views["displayed_language"] == "uz"
    assert views["presentations"]["ru"]["state"] == views["presentations"]["uz-cyrl"]["state"] == "READY"


@pytest.mark.parametrize("mode,reason", [
    ("omit_key", "semantic_fidelity_not_verified"),
    # The retired call named a missing locale verification_language_coverage_invalid;
    # VERIFY's presentation_fidelity has one reason for any verdict it did not give.
    ("omit_locale", "semantic_fidelity_not_verified"),
])
def test_a_missing_verdict_is_never_a_pass(mode, reason):
    """A verifier that says nothing about a sentence (or a locale) has not
    accepted it: its sentence is held and release stays blocked.
    Adopted from the independent audit's scratch negatives."""
    master = p.make_master(PLAN)
    table = {lang: dict(TRANSLATED[lang]) for lang in LOCALES}
    table["uz"][INSTRUCTION] = "Keep your left knee straight; never bend it beyond ninety degrees."
    paraphrased = INSTRUCTION

    def verdict(english, lang):
        if lang != "uz":
            return True
        if mode == "omit_locale" or english == paraphrased:
            return None
        return True

    views = _derive(master, table, verdict=verdict, requested="uz")
    row = _assert_explicit_hold_blocks_release(master, views, "uz", ["phases.0.exercises.0.instructions"])
    assert row["held_paths"]["phases.0.exercises.0.instructions"]["problem"] == reason
    assert views["displayed_language"] == "uz"
    assert views["presentations"]["ru"]["state"] == views["presentations"]["uz-cyrl"]["state"] == "READY"


# --- H5: completing an incomplete draft redoes only what was not verified -----

def test_a_refresh_after_an_incomplete_generation_retranslates_only_the_unverified_sentence():
    """Live preview 2026-10-07 (984839ae): one ru sentence of 174 rejected twice
    left ru UNVERIFIED with no text; every verified ru sentence was discarded, so
    completing the draft meant translating and verifying the whole locale again.
    The verified sentences are evidence; a refresh reuses them and sends only
    the sentence that was never verified."""
    from app.features.plan_generation.application.presentation_refresh import refresh_master_presentations

    master = _rich_master()
    table = _fixture_table(master)
    rejected = "phases.0.exercises.0.contraindications"
    views = _build_rejecting(master, table, lang="ru", path=rejected,
                             validate_body=p.valid_final_presentation_body)
    ru = _assert_explicit_hold_blocks_release(master, views, "ru", [rejected])
    assert p.materialize_presentation(master, ru, expected_language="ru")
    seen = []
    policy = SimpleNamespace(field_classification_map={}, acute_disposition_rules={},
                             classification_of=lambda key: "CLINICAL_REQUIRED",
                             privacy_policy_for=lambda provider: SimpleNamespace(allowed_classifications={"CLINICAL_REQUIRED"}))
    refreshed = asyncio.run(refresh_master_presentations(
        master=master, requested_language="ru", call=_translator(table, seen=seen),
        record=lambda stage, count, response: SimpleNamespace(operation=stage),
        deadline=time.monotonic() + 120, policy=policy, provider="fixture", previous_presentations=views))
    source = p._authored_texts(master)
    sent = [(_BACK[wire], entry["path"]) for request in seen if request.tool_name == p.TRANSLATE_STAGE
            for entry in json.loads(request.user_message)["source"]["entries"].values() for wire in entry["targets"]]
    assert sent == [("ru", rejected)]
    judged = [entry["path"] for request in seen if request.tool_name == p.VERIFY_STAGE
              for entry in json.loads(request.user_message)["source"]["entries"].values()]
    assert judged == [rejected]
    for lang in LOCALES:
        row = refreshed["presentations"][lang]
        assert row["state"] == "READY", (lang, row["reason"])
        body = p.materialize_presentation(master, row, expected_language=lang)
        assert _leaves(body)[rejected] == table[lang][source[rejected]]


def test_retained_verified_text_of_an_unverified_locale_is_never_delivered():
    """The retained sentences are reuse evidence only: the locale stays
    undeliverable, unapprovable and absent from the available languages."""
    from app.features.plan_generation.application.presentation_authority import (
        presentation_blocker, project_presentation,
    )
    master = _rich_master()
    views = _build_rejecting(master, _fixture_table(master), lang="ru", path="safety_alerts.0.alert")
    # Historical UNVERIFIED rows remain unavailable even when they carry reusable text.
    views["presentations"]["ru"].update(state="UNVERIFIED", reason="semantic_fidelity_not_verified")
    result = {**deepcopy(master["plan"]), "__meta": {"artifact": {"clinical_master": master, "plan_presentations": views}}}
    assert presentation_blocker(result) == {"language": "ru", "state": "UNVERIFIED"}
    projected, info = project_presentation(result, "ru")
    # LANG-2: the Russian view is Russian or withheld, never the English master as the plan.
    assert info["displayed_language"] == projected["output_language"] == "ru"
    assert _not_ready_core(info["not_ready"]) == {"state": "NOT_READY", "language": "ru", "view_state": "UNVERIFIED",
                                 "reason": views["presentations"]["ru"]["reason"]}
    assert "ru" not in info["available_languages"]
    assert "safety_alerts" not in projected
