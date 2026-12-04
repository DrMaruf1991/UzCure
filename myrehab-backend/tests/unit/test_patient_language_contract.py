"""Text bound for the PATIENT must be in the patient's language.

Proven end to end on production, 2026-08-30 (commit 350dda45), complete
767-word case, real Chrome:

    doctor-plans-gate.tsx:378   clinician_language = the doctor's UI locale ("en")
    use_case.py                 interpret(clinician_language="en", ...)
    interpret()                 boundaries/risks authored in ENGLISH
    _canonical_patient_context_claim()
                                joins those exact English strings
    _schema_safe_patient_context_replacement()
                                writes them INTO the patient-facing claim graph
    ru / uz-Cyrl                script gate rejects  -> CLAIM_EVIDENCE_BLOCKED
    uz                          script gate is BLIND -> English shipped to patient

The `uz` run that passed every gate delivered:

    safety_alerts[0].alert  = "Operatsiya qilingan tizzaga tiz choʻkmang"
    safety_alerts[0].detail = "Do not kneel on the operated right knee until
                               surgical review on 2026-09-08. ..."

It was the SERVER, not the model, that put English there - which is why no
prompt change could fix those fields, and why the earlier structural-field fix
moved the failure without removing it.

Two invariants are pinned here:

1. Compliance is a LANGUAGE question, not a script question. Enforcing it by
   script is only accidentally correct for the two Cyrillic languages.
2. Canonical case-fact text may be spliced into the patient graph ONLY when it
   is already in the patient's language. Otherwise the author's own localized
   value stands and faces independent verification like every other claim.
"""

from __future__ import annotations

from app.features.plan_generation.domain.entities import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import (
    language_mismatch_paths,
    script_mismatch_paths,
)

# Verbatim from the plan production shipped to an Uzbek patient.
SHIPPED_ENGLISH = (
    "Do not kneel on the operated right knee until surgical review on "
    "2026-09-08. Avoid high-impact loading and running."
)
SHIPPED_UZBEK = (
    "Yangi boldir ogʻrigʻi yoki shishi, koʻkrak ogʻrigʻi, nafas qisishi, "
    "hushdan ketish yoki SpO2 pasayishi"
)

UZ_PLAN = {"safety_alerts": [{"alert": "Ogohlantirish", "detail": SHIPPED_ENGLISH}]}


def test_script_gate_is_blind_to_english_in_a_latin_script_language() -> None:
    """The defect, pinned. This is WHY uz shipped English and ru did not."""
    assert script_mismatch_paths(UZ_PLAN, PlanLanguage.from_str("uz")) == []
    # The identical string is caught the moment Cyrillic is expected. (The
    # Uzbek `alert` beside it is also non-Cyrillic, so ru flags both fields —
    # what matters is that the English detail is seen at all.)
    assert "safety_alerts.0.detail" in script_mismatch_paths(
        UZ_PLAN, PlanLanguage.from_str("ru")
    )


def test_language_gate_catches_english_in_every_non_english_language() -> None:
    for code in ("uz", "ru", "uz-cyrl"):
        assert "safety_alerts.0.detail" in language_mismatch_paths(
            UZ_PLAN, PlanLanguage.from_str(code)
        ), code
    # For Uzbek-Latin the English detail is the ONLY offending field: the Uzbek
    # `alert` beside it is correct, and only the language gate can tell them
    # apart at all.
    assert language_mismatch_paths(UZ_PLAN, PlanLanguage.from_str("uz")) == [
        "safety_alerts.0.detail"
    ]


def test_language_gate_accepts_english_when_english_was_requested() -> None:
    assert language_mismatch_paths(UZ_PLAN, PlanLanguage.from_str("en")) == []


def test_language_gate_does_not_flag_uzbek_prose_carrying_latin_terms() -> None:
    """False-positive guard.

    Measured on the real shipped plan: 63 prose fields, exactly 1 flagged.
    Latin drug names, units and abbreviations inside Uzbek prose must pass.
    """
    plan = {
        "safety_alerts": [{"alert": "VTE shubhasi", "detail": SHIPPED_UZBEK}],
        "medication_schedule": [
            {
                "medication": "Enoxaparin",
                "instructions": "Kuniga bir marta 40 mg teri ostiga, SpO2 nazorati bilan",
            }
        ],
    }
    assert language_mismatch_paths(plan, PlanLanguage.from_str("uz")) == []
