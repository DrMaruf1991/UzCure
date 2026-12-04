"""Audit X1-X3 (owner spec 2026-10-04: no language detector, no keyword router).

Which language a field is written in is judged by the LLM itself: Call 3 returns
LANGUAGE_MEANING_ERROR per claim (llm_functions.ARTIFACT_VERDICTS; the
translation instruction in the verify prompt), and the pipeline repairs or
withholds such a leaf. The server keeps one functional contract of its own: the
whole-script check (Latin vs Cyrillic by Unicode range).

What these tests forbid was hardcoded language knowledge:
  X1 domain/language_detect.py `_EN_MARKERS` (English function and medical words)
  X2 domain/language_detect.py `_UZ_MARKERS` (Uzbek words) and `is_probably_english`
  X3 infrastructure/language_check.py `_RUSSIAN_ONLY_LETTERS` + `_other_cyrillic_language`
     (letters that "prove" Russian vs Uzbek Cyrillic)
wired through language_check.language_mismatch_paths -> worker._language_self_report
-> _self_check `language_inconsistent` -> the `plan_self_check_failed` escalation.
"""

from __future__ import annotations

import importlib

import pytest

from app.features.plan_generation.domain import GeneratePlanCommand, PlanLanguage
from app.features.plan_generation.jobs.worker import _language_self_report, _self_check


def _cmd(language: PlanLanguage) -> GeneratePlanCommand:
    return GeneratePlanCommand(
        doctor_id=1, clinic_id=1, case_history_text="x" * 40, output_language=language
    )


def test_the_word_list_language_detector_is_gone():
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("app.features.plan_generation.domain.language_detect")


def test_the_language_check_holds_no_letter_or_word_detector():
    from app.features.plan_generation.infrastructure import language_check

    for name in (
        "is_probably_english",
        "_other_cyrillic_language",
        "_RUSSIAN_ONLY_LETTERS",
        "language_mismatch_paths",
    ):
        assert not hasattr(language_check, name), name


def test_an_english_sentence_in_a_latin_plan_is_not_judged_by_a_word_list():
    """The detector flagged this from its marker words; only the verifier may."""
    public = {
        "output_language": "uz",
        "plan_metadata": {"diagnosis_short": "Tizza artroplastikasidan keyingi holat"},
        "safety_alerts": [
            {
                "alert": "Operatsiya qilingan tizzaga tiz cho‘kmang",
                "detail": "Do not kneel on the operated knee and stop if the pain gets worse.",
            }
        ],
    }
    report = _language_self_report(_cmd(PlanLanguage.UZ), public)
    assert report["field_language_mismatches"] == []
    assert report["consistent"] is True, report["mismatches"]


def test_a_russian_word_in_an_uzbek_cyrillic_plan_is_not_judged_by_its_letters():
    public = {
        "output_language": "uz-cyrl",
        "plan_metadata": {"diagnosis_short": "Тизза артропластикасидан кейинги ҳолат"},
        "safety_alerts": [{"alert": "Огриқ кучайса", "detail": "прекратите, если вы почувствуете слабость"}],
    }
    report = _language_self_report(_cmd(PlanLanguage.UZ_CYRILLIC), public)
    assert report["field_language_mismatches"] == []


def test_a_delivered_claim_the_verifier_judged_in_the_wrong_language_is_reported():
    public = {
        "output_language": "uz",
        "plan_metadata": {"diagnosis_short": "Tizza artroplastikasidan keyingi holat"},
    }
    verdicts = [
        {"claim_path": "plan.safety_alerts.0.detail", "verdict": "LANGUAGE_MEANING_ERROR"},
        {"claim_path": "plan.safety_alerts.1.detail", "verdict": "LANGUAGE_MEANING_ERROR"},
        {"claim_path": "plan.plan_metadata.diagnosis_short", "verdict": "SUPPORTED"},
    ]
    report = _language_self_report(
        _cmd(PlanLanguage.UZ),
        public,
        verdicts=verdicts,
        withheld=["plan.safety_alerts.1.detail"],
    )
    # The withheld one never reached the plan; the delivered one is the fault.
    assert report["field_language_mismatches"] == ["plan.safety_alerts.0.detail"]
    assert report["consistent"] is False
    check = _self_check({"language": report})
    assert [v["code"] for v in check["violations"]] == ["language_inconsistent"]


def test_the_whole_script_check_stays():
    """Cyrillic in a Latin plan is a script fact (Unicode range), still reported."""
    public = {"output_language": "uz", "plan_metadata": {"diagnosis_short": "Тизза ҳолати"}}
    report = _language_self_report(_cmd(PlanLanguage.UZ), public)
    assert report["consistent"] is False
    assert report["field_script_mismatches"] == ["plan_metadata.diagnosis_short"]
