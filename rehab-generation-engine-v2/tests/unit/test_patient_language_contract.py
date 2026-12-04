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
   script is only accidentally correct for the two Cyrillic languages. The
   language question is the verifier's (Call 3 LANGUAGE_MEANING_ERROR per
   claim, owner spec 2026-10-04, audit X1-X3); the server keeps no word or
   letter list to answer it, and reports a delivered claim the verifier judged
   in the wrong language.
2. Canonical case-fact text may be spliced into the patient graph ONLY when it
   is already in the patient's language. Otherwise the author's own localized
   value stands and faces independent verification like every other claim.
"""

from __future__ import annotations

from app.features.plan_generation.domain.entities import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import script_mismatch_paths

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


def test_the_verifiers_language_verdict_on_the_shipped_field_is_reported() -> None:
    """The shipped English detail is the verifier's to judge, per claim."""
    from app.features.plan_generation.domain import GeneratePlanCommand
    from app.features.plan_generation.jobs.worker import _language_self_report

    cmd = GeneratePlanCommand(
        doctor_id=1, clinic_id=1, case_history_text="x" * 40, output_language="uz"
    )
    public = {"output_language": "uz", **UZ_PLAN}
    report = _language_self_report(
        cmd,
        public,
        verdicts=[{"claim_path": "plan.safety_alerts.0.detail", "verdict": "LANGUAGE_MEANING_ERROR"}],
    )
    assert report["field_language_mismatches"] == ["plan.safety_alerts.0.detail"]
    assert report["consistent"] is False
    # Without the verifier's verdict the server does not guess from words.
    assert _language_self_report(cmd, public)["field_language_mismatches"] == []
