"""Software isolation and verifier gates; not language-quality validation."""

import asyncio
from copy import deepcopy
from contextlib import nullcontext
from unittest.mock import patch
import json
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.infrastructure.fixture_provider import in_script


PLAN = {"phases": [{"exercises": [{"exercise_id": None, "need_id": "gait", "sets": 2,
          "reps": 8, "evidence_pmids": ["123"], "name": "Assisted walking",
          "instructions": "Use left arm support on day 18, 2 times. Do not walk alone."}]}],
        "medication_schedule": [{"medication": "Drug X", "dose": "5 mg", "dose_times": ["08:00"]}]}


def _run(*, change=None, reject=None, remaining=None, used=3, presentations_used=0, validate_body=None, plan=PLAN, registry_rows=()):
    # AUTHOR supplies translations; VERIFY supplies independent judgments.
    # Materialization spends no new request or dispatch budget.
    master = p.make_master(plan, registry_rows)
    source = p._authored_texts(master)
    rows = {lang: dict(source) for lang in p.LANGUAGES[1:]}
    if change:
        change(rows)
    pairs = {english: {lang: in_script("translated " + rows[lang][path], lang) for lang in p.LANGUAGES[1:]}
             for path, english in source.items()}
    for lang, texts in rows.items():
        for path, text in texts.items():
            if path not in source:
                pairs.setdefault(path, {})[lang] = in_script(text, lang)
    pairs.update(p.registry_presentation_pairs(master.get('registry_text_bindings') or {}))
    fidelity = {english: {lang: lang != reject for lang in p.LANGUAGES[1:]} for english in pairs}
    views = p.derive_presentations(master=master, requested='ru', pairs=pairs,
                                  fidelity=fidelity, validate_body=validate_body)
    return master, views, []


def test_ready_presentations_preserve_structure_ids_dose_evidence_and_master():
    original = deepcopy(PLAN)
    master, views, calls = _run()
    assert calls == []
    assert views["displayed_language"] == "ru"
    assert set(views["presentations"]) == set(p.LANGUAGES)
    for lang, row in views["presentations"].items():
        projected = p.materialize_presentation(master, row, expected_language=lang)
        exercise = projected["phases"][0]["exercises"][0]
        assert (exercise["exercise_id"], exercise["need_id"], exercise["sets"], exercise["reps"],
                exercise["evidence_pmids"]) == (None, "gait", 2, 8, ["123"])
        assert projected["medication_schedule"] == original["medication_schedule"]
    assert PLAN == original and master["plan"] == original


@pytest.mark.parametrize("path,value", [
    ("phases.0.exercises.0.sets", "99"),
    ("phases.0.exercises.0.exercise_id", "EX-OTHER"),
    ("phases.0.exercises.0.evidence_pmids.0", "999"),
])
def test_translator_cannot_modify_clinical_values_or_identifiers(path, value):
    def change(rows):
        rows['ru'][path] = value
    master, views, calls = _run(change=change)
    body = p.materialize_presentation(master, views['presentations']['ru'], expected_language='ru')
    ex = body['phases'][0]['exercises'][0]
    assert (ex['sets'], ex['exercise_id'], ex['evidence_pmids']) == (2, None, ['123'])
    assert calls == [] and master['plan'] == PLAN


def test_numeric_prose_drift_is_rejected_before_semantic_verification():
    def change(rows):
        key = 'phases.0.exercises.0.instructions'
        rows['ru'][key] = rows['ru'][key].replace('day 18', 'day 19')
    master, views, calls = _run(change=change)
    assert views['presentations']['ru']['state'] == 'UNVERIFIED'
    assert views['presentations']['ru']['text_by_path'] == {}
    assert calls == [] and master['plan'] == PLAN


@pytest.mark.parametrize("drift", ["Use right arm support on day 18, 2 times. Do not walk alone.",
                                  "Use left arm support on day 18, 2 times. Walk alone.",
                                  "Use left arm support after day 18, 2 times. Do not walk alone."])
def test_laterality_negation_or_timing_drift_needs_independent_semantic_acceptance(drift):
    def change(rows):
        rows["ru"]["phases.0.exercises.0.instructions"] = drift
    # OWNER DECISION 2 (2026-10-16): a sentence the verifier did not confirm is HELD by
    # name and its language is delivered with it marked; approval refuses
    # PRESENTATION_TEXT_HELD until the doctor attests or edits it. Nothing held is
    # presented as verified. (Previously the whole language closed: measured on staging
    # e6c0b2ef, 8 of 8 withheld locale views were one such sentence.)
    # A laterality, negation or timing drift is caught only by the verifier: the
    # sentence is delivered HELD and marked, never as verified, and the plan cannot
    # be approved or delivered to the patient until the doctor attests or edits it.
    master, views, calls = _run(change=change, reject="ru")
    assert calls == []
    ru = views["presentations"]["ru"]
    # `_run(reject="ru")` rejects every Russian sentence: all of them are held.
    assert ru["state"] == "READY" and "phases.0.exercises.0.instructions" in ru["held_paths"]
    assert set(ru["held_paths"]) == set(p._authored_texts(master))
    assert ru["held_paths"]["phases.0.exercises.0.instructions"]["text"] == in_script("translated " + drift, "ru")
    assert views["displayed_language"] == "ru"
    body = p.materialize_presentation(master, ru, expected_language="ru")
    assert body["phases"][0]["exercises"][0]["instructions"] == in_script("translated " + drift, "ru")


@pytest.mark.parametrize("kwargs", [{"remaining": 5}, {"presentations_used": 2}])
def test_unfunded_presentation_is_explicit_and_never_regenerates_master(kwargs):
    # Already recorded answers require no new dispatch budget, even on a late read.
    master, views, calls = _run(**kwargs)
    assert calls == [] and master['plan'] == PLAN
    assert views['presentations']['ru']['state'] == 'READY'


def test_two_clinical_verification_batches_do_not_consume_presentation_operations():
    master, views, calls = _run(used=4)
    assert calls == []
    assert views["presentations"]["ru"]["state"] == "READY"
    assert master["plan"] == PLAN


def test_master_edit_invalidates_derived_presentations_and_stale_revision_is_refused():
    master, views, _ = _run()
    changed = deepcopy(PLAN)
    changed["phases"][0]["exercises"][0]["sets"] = 3
    newer = p.make_master(changed)
    with pytest.raises(ValueError, match="unavailable or stale"):
        p.materialize_presentation(newer, views["presentations"]["ru"], expected_language="ru")
    stale = p.invalidate_presentations(newer, views)
    assert stale["displayed_language"] == "en"
    assert all(stale["presentations"][lang]["state"] == "STALE" for lang in p.LANGUAGES[1:])


def test_master_tampering_is_refused_even_with_matching_presentation_revision():
    master, views, _ = _run()
    master["plan"]["phases"][0]["exercises"][0]["sets"] = 99
    with pytest.raises(ValueError, match="master revision mismatch"):
        p.materialize_presentation(master, views["presentations"]["en"], expected_language="en")


def test_semantic_acceptance_cannot_override_the_delivered_body_contract():
    master, views, calls = _run(validate_body=lambda body: False)
    assert calls == []
    assert views["presentations"]["ru"]["state"] == "UNVERIFIED"
    assert views["presentations"]["ru"]["reason"] == "presentation_body_contract_invalid"
    assert views["displayed_language"] == "en" and master["plan"] == PLAN


def test_bounded_presentation_wire_schemas_stay_within_provider_limits():
    from app.features.plan_generation.application.verifier_source_contract import _schema_limits
    from app.features.plan_generation.infrastructure.openai_provider import _to_openai_strict_schema
    from app.features.plan_generation.application.llm_functions import presentation_text_entry_schema, with_presentation_fidelity
    base = {'type': 'object', 'properties': {}, 'additionalProperties': False}
    for schema in (presentation_text_entry_schema(), with_presentation_fidelity(base, ['text_1', 'text_2'])):
        assert _schema_limits(_to_openai_strict_schema(schema))[2] is None


def test_registry_names_and_instructions_are_never_sent_for_model_translation():
    plan, row = _registry_fixture()
    master, views, calls = _run(plan=plan, registry_rows=[row])
    assert calls == []
    for call in calls:
        source = {entry["path"] for entry in json.loads(call.user_message)["source"]["entries"].values()}
        assert "phases.0.exercises.0.name" not in source
        assert "phases.0.exercises.0.instructions" not in source
        assert "reassessment.0" in source
        if "translations" in json.loads(call.user_message):
            assert all("phases.0.exercises.0.instructions" not in texts
                       for texts in json.loads(call.user_message)["translations"].values())
    projected = p.materialize_presentation(master, views["presentations"]["ru"], expected_language="ru")
    exercise = projected["phases"][0]["exercises"][0]
    assert exercise["exercise_id"] == "EX-1"
    assert exercise["name"] == row.display_name_ru
    assert exercise["instructions"] == row.instructions["ru"]
    binding = master["registry_text_bindings"]["phases.0.exercises.0.instructions"]
    assert binding["registry_id"] == "EX-1" and binding["registry_content_sha256"] == "a" * 64


def _registry_fixture():
    plan = deepcopy(PLAN)
    plan["reassessment"] = ["A supervised individual programme."]
    plan["phases"][0]["exercises"][0]["exercise_id"] = "EX-1"
    row = SimpleNamespace(exercise_id="EX-1", registry_content_sha256="a" * 64,
                          canonical_name="Assisted walking", display_name_en="Assisted walking",
                          display_name_ru="Ходьба с помощью", display_name_uz_latn="Yordam bilan yurish",
                          display_name_uz_cyrl="Ёрдам билан юриш",
                          instructions={"en": PLAN["phases"][0]["exercises"][0]["instructions"],
                                        "ru": "Точная сохранённая инструкция: 18, 2.", "uz-Latn": "Saqlangan yo‘riqnoma: 18, 2.",
                                        "uz-Cyrl": "Сақланган йўриқнома: 18, 2."})
    return plan, row


def test_missing_registry_translation_is_a_typed_gap_never_synthesized():
    plan, row = _registry_fixture()
    row.instructions.pop("ru")
    master, views, calls = _run(plan=plan, registry_rows=[row])
    assert views["presentations"]["ru"]["state"] == "MISSING"
    assert views["presentations"]["ru"]["reason"] == "registry_locale_unavailable"
    assert views["displayed_language"] == "en"
    for call in calls:
        assert "phases.0.exercises.0.instructions" not in json.loads(call.user_message)["source"]["entries"]
    with pytest.raises(ValueError, match="unavailable or stale"):
        p.materialize_presentation(master, views["presentations"]["ru"], expected_language="ru")


def test_review_only_edit_preserves_master_registry_snapshot_revision():
    plan, row = _registry_fixture()
    master = p.make_master(plan, [row])
    unchanged = p.revise_master(plan, master)
    assert unchanged == master
    changed = deepcopy(plan)
    changed["phases"][0]["exercises"][0]["instructions"] = "Doctor changed instruction."
    revised = p.revise_master(changed, master)
    bindings = revised["registry_text_bindings"]
    assert bindings["phases.0.exercises.0.name"]["state"] == "BOUND"
    assert bindings["phases.0.exercises.0.instructions"]["state"] == "MISSING"
    assert revised["revision"] != master["revision"]


def test_medication_time_labels_are_presented_without_changing_exact_schedule_or_dose():
    plan = {"medication_schedule": [
        {"time": "after breakfast", "dose_times": ["08:00"], "dose": "5 mg", "medication": "Drug X"},
        {"time": "08:00", "dose_times": ["08:00"], "dose": "5 mg", "medication": "Drug X"},
    ]}
    assert p.presentation_texts(plan) == {"medication_schedule.0.time": "after breakfast"}


def test_public_derived_machine_metadata_cannot_expand_translation_authority():
    plan = deepcopy(PLAN)
    plan["phases"][0]["exercises"][0]["dose_applicability"] = {
        "dimensions": {"sets": {"state": "UNKNOWN"}}, "reason": "Computed diagnostic",
    }
    plan["start_date_default"] = {"rule": "server_default", "date": "2026-10-07"}
    paths = p.presentation_texts(plan)
    assert "phases.0.exercises.0.instructions" in paths
    assert not any("dose_applicability" in path or path.startswith("start_date_default") for path in paths)
