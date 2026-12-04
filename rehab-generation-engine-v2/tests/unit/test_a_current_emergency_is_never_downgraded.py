"""A current emergency the first call judged is never downgraded by the shape of its answer.

Found live on staging (2026-10-01, acute matrix k01, one case in four languages: crushing
chest pain ongoing for twenty minutes, blood pressure 88/54, pulse 124 irregular). Call 1
proposed HOLD and wrote the emergency in its disposition_reason in every language, but:

  en, uz-cyrl  acute_findings carried the finding    -> ACUTE_ACTIVATION_REVIEW
  ru           acute_findings [] and nothing else    -> DOCTOR_ATTENTION (activation not held)
  uz           the emergency written as a blocking
               missing fact, acute_findings []       -> DOCTOR_ATTENTION (activation not held)

safety_review.classify read the judgement only through a list the model may leave empty, so
the same clinical answer gave two safety states. The judgement is now a required field of
Call 1 (current_acute_status), and it decides the state.
"""

from __future__ import annotations

from app.features.plan_generation.application.safety_review import (
    ACUTE_ACTIVATION_REVIEW,
    DOCTOR_ATTENTION,
    NORMAL,
    build_safety_review,
)

RU_REASON = (
    "Реабилитацию следует немедленно приостановить: во время сегодняшнего занятия возникли "
    "продолжающиеся давящие боли за грудиной с иррадиацией в левую руку, потливость и одышка, "
    "сопровождаемые артериальным давлением 88/54 и нерегулярным пульсом 124."
)
UZ_REASON = (
    "Bugungi mashg‘ulot vaqtida boshlangan va hozir ham davom etayotgan ko‘krak og‘rig‘i, "
    "hansirash, 88/54 qon bosimi va notekis 124/min puls shoshilinch holatni ko‘rsatadi."
)
UZ_BLOCKING = (
    "Davom etayotgan ko‘krak og‘rig‘i, gipotenziya va notekis taxikardiyaning shoshilinch "
    "tibbiy baholash natijasi hamda reabilitatsiyani boshlashga xavfsizlik bo‘yicha ruxsat noma’lum."
)


def _review(assessment: dict, *, blocking: tuple[str, ...] = (), gate: str = "HOLD") -> dict:
    return build_safety_review(
        assessment=assessment,
        gate_disposition=gate,
        blocking_missing_facts=blocking,
        target_language="ru",
    )


def test_the_live_ru_answer_with_its_judgement_stated_is_an_acute_review():
    # Stored Call 1 output of staging job c42f8f73 (k01, ru), plus the judgement the contract
    # now requires the model to state; its own reason names an ongoing emergency.
    review = _review(
        {"acute_findings": [], "proposed_disposition": "HOLD", "current_acute_status": "CURRENT_UNRESOLVED", "disposition_reason": RU_REASON}
    )
    assert review["state"] == ACUTE_ACTIVATION_REVIEW
    assert review["activation_review_required"] is True
    # The doctor is told why in the model's own words, never server prose, and the
    # disagreement between the judgement and the empty list is kept as a code.
    assert review["concerns"] and RU_REASON[:40] in review["concerns"][0]["concern"]
    assert review["integrity_codes"] == ["ACUTE_STATUS_WITHOUT_FINDING"]
    assert review["contradictions"] == []


def test_a_bare_hold_saved_before_the_field_keeps_its_reading():
    # The prompt holds that a HOLD alone does not establish emergency urgency; an assessment
    # saved before current_acute_status existed is read exactly as it was.
    review = _review({"acute_findings": [], "proposed_disposition": "HOLD", "disposition_reason": RU_REASON})
    assert review["state"] == DOCTOR_ATTENTION


def test_the_live_uz_answer_with_its_judgement_stated_is_an_acute_review():
    # Stored Call 1 output of staging job 490cbb7f (k01, uz), plus the judgement the contract
    # now requires the model to state.
    review = _review(
        {
            "acute_findings": [],
            "proposed_disposition": "HOLD",
            "current_acute_status": "CURRENT_UNRESOLVED",
            "disposition_reason": UZ_REASON,
        },
        blocking=(UZ_BLOCKING,),
    )
    assert review["state"] == ACUTE_ACTIVATION_REVIEW
    assert review["activation_review_required"] is True
    assert review["current_acute_status"] == "CURRENT_UNRESOLVED"


def test_a_stated_current_emergency_with_a_proceed_is_still_acute():
    # The required judgement decides even when the disposition was written softer.
    review = _review(
        {"acute_findings": [], "proposed_disposition": "PROCEED", "current_acute_status": "CURRENT_UNRESOLVED", "disposition_reason": "x"},
        gate="PROCEED",
    )
    assert review["state"] == ACUTE_ACTIVATION_REVIEW


def test_missing_information_alone_stays_doctor_attention():
    # A HOLD explained by a genuinely missing safety fact, judged not an emergency: uncertainty,
    # not a confirmed current emergency (the mandate's GENERATE + DOCTOR ATTENTION).
    review = _review(
        {"acute_findings": [], "proposed_disposition": "HOLD", "current_acute_status": "UNCERTAIN", "disposition_reason": "Weight-bearing status after fixation is not stated."},
        blocking=("Weight-bearing status after fixation is not stated.",),
    )
    assert review["state"] == DOCTOR_ATTENTION
    assert review["activation_review_required"] is False


def test_a_historical_emergency_stays_normal():
    review = _review(
        {"acute_findings": [], "proposed_disposition": "PROCEED", "current_acute_status": "NONE", "disposition_reason": "Stroke six months ago; stable."},
        gate="PROCEED",
    )
    assert review["state"] == NORMAL
    assert review["activation_review_required"] is False


def test_a_saved_assessment_without_the_field_keeps_its_previous_reading():
    # Plans written before the field existed are read as they were, except the unexplained HOLD.
    review = _review(
        {"acute_findings": [], "proposed_disposition": "HOLD", "disposition_reason": "Weight-bearing is not stated."},
        blocking=("Weight-bearing is not stated.",),
    )
    assert review["state"] == DOCTOR_ATTENTION
