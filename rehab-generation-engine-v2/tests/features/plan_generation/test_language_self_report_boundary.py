"""Actual synthetic staging job 415bf710: JSON keys are not clinical prose."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from app.features.plan_generation.domain import GeneratedPlan, GeneratePlanCommand, PlanLanguage
from app.features.plan_generation.jobs.worker import _language_self_report


def command():
    return GeneratePlanCommand(
        doctor_id=1, clinic_id=1, case_history_text="x" * 40,
        output_language=PlanLanguage.UZ_CYRILLIC,
        output_language_requested="uz-cyrl", output_language_source="request",
    )


@pytest.fixture
def actual_public():
    return json.loads((Path(__file__).parents[2] / "fixtures" /
                       "cyrillic_415_language_public.json").read_text(encoding="utf-8"))


def test_actual_public_language_report_does_not_score_serialized_keys(actual_public):
    before = deepcopy(actual_public)
    # Historical captured observation is evidence, not rewritten by the new report.
    assert actual_public["__meta"]["language"]["consistent"] is False
    assert len(actual_public["__meta"]["language"]["foreign_prose_words"]) == 22
    # The worker scores this typed public plan, before the route annotates dose
    # applicability/finding IDs and before the worker assembles operator __meta.
    worker_public = GeneratedPlan.model_validate(actual_public).to_api_dict()
    report = _language_self_report(command(), worker_public)
    assert report["consistent"] is True, report
    assert report["foreign_prose_words"] == []
    assert report["field_script_mismatches"] == []
    assert actual_public == before


def test_reobserving_full_dto_does_not_scan_metadata_copies(actual_public):
    # The full GET DTO has additional controlled codes; do not claim that its
    # whole report is the worker's historical input or erase its old observation.
    report = _language_self_report(command(), actual_public)
    assert report["foreign_prose_words"] == []


@pytest.mark.parametrize("branch", ["claim_provenance", "findings", "__meta"])
def test_duplicate_provenance_and_operator_metadata_do_not_change_observation(actual_public, branch):
    before = _language_self_report(command(), actual_public)
    if branch == "__meta":
        actual_public[branch]["duplicated_operator_text"] = "Wrong English diagnostic words " * 100
    else:
        actual_public[branch] *= 5
    assert _language_self_report(command(), actual_public) == before


def test_single_foreign_word_in_clinical_prose_still_fails(actual_public):
    actual_public["phases"][0]["duration"] = "Кейин reassessment ўтказилади"
    report = _language_self_report(command(), actual_public)
    assert report["consistent"] is False
    assert report["foreign_prose_words"] == ["reassessment"]


def test_whole_english_clinical_field_still_fails(actual_public):
    actual_public["phases"][0]["goal"] = "The patient should perform the exercise daily"
    report = _language_self_report(command(), actual_public)
    assert report["consistent"] is False
    assert "phases.0.goal" in report["field_script_mismatches"]


def test_mixed_script_clinical_word_still_fails(actual_public):
    actual_public["phases"][0]["goal"] = "Бемор учун амaliy машқ"
    report = _language_self_report(command(), actual_public)
    assert report["consistent"] is False
    assert "амaliy" in report["mixed_script_words"]


@pytest.mark.parametrize("path,english", [
    ("medication_schedule.0.time", "Time not specified in the source record"),
    ("actions.reject_button", "Reject this rehabilitation plan"),
    ("actions.approve_button", "Approve this rehabilitation plan"),
    ("actions.edit_button", "Edit this rehabilitation plan"),
])
def test_observer_includes_schema_localized_time_and_action_labels(actual_public, path, english):
    public = GeneratedPlan.model_validate(actual_public).to_api_dict()
    if path.startswith("medication_schedule"):
        public["medication_schedule"][0]["time"] = english
    else:
        public["actions"][path.split(".")[1]] = english
    report = _language_self_report(command(), public)
    assert report["consistent"] is False, report
    assert path in report["field_script_mismatches"]


@pytest.mark.parametrize("language,time,label", [
    (PlanLanguage.UZ_CYRILLIC, "Вақти кўрсатилмаган", "Рад этиш"),
    (PlanLanguage.UZ_CYRILLIC, "08:00", "Рад этиш"),
    (PlanLanguage.UZ_CYRILLIC, "08:00 AM", "Рад этиш"),
    (PlanLanguage.RU, "Время не указано", "Отклонить план"),
    (PlanLanguage.RU, "08:00", "Отклонить план"),
    (PlanLanguage.UZ, "Vaqti ko‘rsatilmagan", "Rad etish"),
    (PlanLanguage.UZ, "08:00", "Rad etish"),
    (PlanLanguage.UZ, "08:00 AM", "Rad etish"),
])
def test_observer_keeps_localized_labels_clock_values_and_controls(language, time, label):
    cmd = command().model_copy(update={"output_language": language,
                                       "output_language_requested": language.value})
    public = {"output_language": language.value,
              "medication_schedule": [{"time": time, "dose_times": ["08:00", "20:00"]}],
              "actions": {"reject_button": label, "approve_button": False,
                          "edit_button": True, "enabled": True}}
    assert _language_self_report(cmd, public)["consistent"] is True


def test_appended_english_sentence_is_language_mismatch_not_script_mismatch(actual_public):
    public = GeneratedPlan.model_validate(actual_public).to_api_dict()
    public["safety_alerts"][0]["detail"] += " The patient should perform the exercise daily."
    # The verifier's verdict names the field (audit X1-X3: no word list here).
    verdicts = [{"claim_path": "plan.safety_alerts.0.detail", "verdict": "LANGUAGE_MEANING_ERROR"}]
    report = _language_self_report(command(), public, verdicts=verdicts)
    assert report["consistent"] is False
    assert report["foreign_prose_words"] == []
    assert report["field_script_mismatches"] == []
    assert report["field_language_mismatches"] == ["plan.safety_alerts.0.detail"]
    assert "wrong-language fields: plan.safety_alerts.0.detail" in report["mismatches"]


def test_known_captured_uzbek_mojibake_remains_wrong_script():
    cmd = command().model_copy(update={"output_language": PlanLanguage.UZ,
                                       "output_language_requested": "uz"})
    public = {"output_language": "uz", "phases": [{"exercises": [
        {"name": "ChoК»milish va gigiena mashqi"},
    ]}]}
    report = _language_self_report(cmd, public)
    assert report["consistent"] is False
    assert report["field_script_mismatches"] == ["phases.0.exercises.0.name"]
    assert report["field_language_mismatches"] == []


@pytest.mark.parametrize("language,prose", [
    (PlanLanguage.UZ_CYRILLIC, "Юришни Timed Up and Go ва Berg Balance Scale билан баҳоланг."),
    (PlanLanguage.RU, "Оцените ходьбу с помощью Timed Up and Go и Berg Balance Scale."),
    (PlanLanguage.UZ, "Yurishni Timed Up and Go va Berg Balance Scale bilan baholang."),
    (PlanLanguage.EN, "Assess walking with Timed Up and Go and Berg Balance Scale."),
])
def test_observer_uses_existing_declared_proper_name_semantics(language, prose):
    cmd = command().model_copy(update={"output_language": language,
                                       "output_language_requested": language.value})
    public = {"output_language": language.value, "reassessment": [prose],
              "untranslated_terms": ["Timed Up and Go", "Berg Balance Scale"],
              "medication_schedule": [{"time": "08:00 AM", "dose_times": ["08:00"]}]}
    report = _language_self_report(cmd, public)
    assert report["consistent"] is True, report
    assert report["field_language_mismatches"] == []
