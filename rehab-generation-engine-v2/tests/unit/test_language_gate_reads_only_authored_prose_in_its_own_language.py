"""Ledger CF-6/A08-2, HX E-F3/F4, HX E-F5: the language gate judges authored
prose, in the plan's own language, and nothing else.

* CF-6: re-run on a stored result, the checker flagged the server's own
  envelope (`escalation_level`, `escalation_reasons.N.code`,
  `ai_disclosure.code`) as wrong-script prose in every Cyrillic plan.
* A08-2: field-level checks asked only "is it Cyrillic", so a Russian field in
  an Uzbek-Cyrillic plan, and an Uzbek-Cyrillic field in a Russian plan, both
  passed. A letter list answered it here until the owner's spec (2026-10-04,
  audit X3) removed it: which language a field is in is the verifier's
  LANGUAGE_MEANING_ERROR verdict, per claim.
* E-F5: a whole-Latin abbreviation value (SpO2, BP, RPE 11-13) in a Cyrillic
  plan was a wrong-script field, so a correct plan reported
  `language_inconsistent` and was escalated `plan_self_check_failed`.
* E-F3/F4: the aggregate `looks_compliant` gate (which rejected a whole plan
  over a non-Latin patient name) has no runtime caller (NOT APPLICABLE: pinned
  here), and the field-level gate does not read the patient's name.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.infrastructure import language_check as lc


# ── CF-6 ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("language", [PlanLanguage.RU, PlanLanguage.UZ_CYRILLIC])
def test_the_servers_own_result_envelope_is_never_read_as_prose(language):
    from app.features.plan_generation.jobs.worker import _outcome_to_result
    from tests.features.plan_generation.jobs.test_worker import _good_outcome

    outcome = _good_outcome()
    result = _outcome_to_result(outcome)
    authored = set(outcome.plan.to_api_dict())
    # Every key the server adds around the authored plan, whatever it is
    # called today or tomorrow, with an escalation reason row present.
    envelope = {key: value for key, value in result.items() if key not in authored}
    envelope["escalation_reasons"] = [{"code": "plan_self_check_failed", "count": 1}]
    envelope["escalation_level"] = "escalated"
    assert lc.script_mismatch_paths(envelope, language) == []


# ── A08-2 ────────────────────────────────────────────────────────────────────


def test_the_two_cyrillic_languages_are_told_apart_by_the_verifier_not_by_letters():
    from app.features.plan_generation.domain import GeneratePlanCommand
    from app.features.plan_generation.jobs.worker import _language_self_report

    cmd = GeneratePlanCommand(
        doctor_id=1, clinic_id=1, case_history_text="x" * 40, output_language="uz-cyrl"
    )
    public = {
        "output_language": "uz-cyrl",
        "goals": ["Тиззани букишни яхшилаш"],
        "summary": "Упражнения для укрепления мышц бедра выполняются ежедневно.",
    }
    assert not hasattr(lc, "_other_cyrillic_language")
    assert _language_self_report(cmd, public)["field_language_mismatches"] == []
    judged = _language_self_report(
        cmd, public, verdicts=[{"claim_path": "plan.summary", "verdict": "LANGUAGE_MEANING_ERROR"}]
    )
    assert judged["field_language_mismatches"] == ["plan.summary"]


@pytest.mark.parametrize(
    ("language", "text"),
    [
        (PlanLanguage.UZ_CYRILLIC, "Эрталаб ва кечқурун таълим бўйича"),
        (PlanLanguage.UZ_CYRILLIC, "Эрталаб"),
        (PlanLanguage.RU, "Наблюдение врача Қодирова два раза в неделю"),
    ],
)
def test_cyrillic_prose_in_a_cyrillic_plan_is_the_right_script(language, text):
    assert lc.script_mismatch_paths({"summary": text}, language) == []


# ── E-F5 ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("language", [PlanLanguage.RU, PlanLanguage.UZ_CYRILLIC])
@pytest.mark.parametrize("value", ["SpO2", "BP", "RPE 11-13", "Berg Balance Scale"])
def test_a_kept_latin_name_or_unit_is_not_a_wrong_script_field(language, value):
    plan = {
        "monitoring": [{"parameter": value, "target": "≥ 92%"}],
        "untranslated_terms": ["Berg Balance Scale"],
    }
    assert lc.script_mismatch_paths(plan, language) == []


@pytest.mark.parametrize("language", [PlanLanguage.RU, PlanLanguage.UZ_CYRILLIC])
def test_untranslated_latin_prose_is_still_a_wrong_script_field(language):
    plan = {"monitoring": [{"parameter": "check oxygen saturation daily"}]}
    assert lc.script_mismatch_paths(plan, language) == ["monitoring.0.parameter"]


def test_a_registry_name_keeps_the_strict_script_question():
    # The catalogue's display name is data: a Latin-only name in a Cyrillic
    # column is a catalogue defect (RG-11), never accepted as a kept name.
    from app.features.plan_generation.application.registry_naming import (
        validated_registry_name,
    )

    assert validated_registry_name("SpO2", PlanLanguage.RU) is None
    assert validated_registry_name("Ходьба", PlanLanguage.RU) == "Ходьба"


# ── E-F3/F4 ──────────────────────────────────────────────────────────────────


def test_the_aggregate_script_gate_has_no_runtime_caller():
    app_root = pathlib.Path(lc.__file__).resolve().parents[3]
    for path in app_root.rglob("*.py"):
        if path.name == "language_check.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id == "looks_compliant":
                raise AssertionError(f"{path} still reaches looks_compliant")


def test_a_non_latin_patient_name_is_not_read_by_the_gate():
    plan = {"patient_name": "Қодиров Ғани", "summary": "Tizzani bukish mashqlari"}
    assert lc.script_mismatch_paths(plan, PlanLanguage.UZ) == []
