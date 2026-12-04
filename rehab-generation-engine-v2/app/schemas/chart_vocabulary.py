"""The Patient 360 chart vocabulary: one module, mirrored by the web client.

Directive 2026-10-18 §4: every clinically editable field supports View → Add → Edit → Save →
Audit History and, where appropriate, the distinct states Not Documented / Not Assessed /
Pending Verification / Not Applicable / Unavailable. The server owns a field's condition:
``patient_chart_service`` returns every field below with a state, and
``app.features.patient360`` records the doctor's statements with reason, author and version.

The web client's ``components/uz/patient360/field-state.ts`` claimed to mirror
``CHART_FIELD_STATES`` here since 2026-10-11; the module did not exist until this one
(Astra P360-01/02, 2026-10-18). ``tests/unit/test_patient360_every_field_states_its_condition.py``
pins the vocabulary; the web contract check reads the same lists from the API.

Nothing here is clinical knowledge: these are field CODES (what a chart can hold) and
technical states (what is known about a code), never values, thresholds or defaults.
"""
from __future__ import annotations

from typing import Final, Literal

CHART_FIELD_STATES: Final[tuple[str, ...]] = (
    "present",              # a recorded value is shown as fact
    "not_recorded",         # nothing holds a value (Not Documented); the server's default
    "not_assessed",         # the clinician states it was not assessed
    "pending_verification", # a value exists but awaits confirmation (shown as pending)
    "not_applicable",       # the clinician states it does not apply (reason required)
    "unavailable",          # the information cannot be obtained (reason recommended)
    "withheld",             # held back by policy (source permission, redaction)
    "stale",                # a recorded value past its review horizon; shown with its age
)
FieldState = Literal[
    "present", "not_recorded", "not_assessed", "pending_verification",
    "not_applicable", "unavailable", "withheld", "stale",
]

# What a doctor may state about a field through the record endpoint.
DOCTOR_STATED_STATES: Final[tuple[str, ...]] = (
    "present", "not_recorded", "not_assessed", "pending_verification", "not_applicable", "unavailable",
)
# States that carry a value.
VALUE_STATES: Final[tuple[str, ...]] = ("present", "pending_verification", "stale")
# States whose statement must say why.
REASON_REQUIRED_STATES: Final[tuple[str, ...]] = ("not_applicable",)

# Who stated a value: the clinician, or the patient / caregiver as relayed by the clinician.
ENTRY_SOURCES: Final[tuple[str, ...]] = ("clinician", "patient_reported")

# Field codes by chart group. The first members are the codes the chart has carried since
# 2026-10-11 (baseline_assessments, patients, allergies, laboratory results); the rest are
# the directive's modules that had no home (histories, hospitalizations and procedures,
# risk factors and problems, diagnosis qualifiers, precautions and escalation, nutrition,
# cognition and ADL). A new code joins one group and FIELD_DOMAIN in the same commit.
CLINICAL_FIELDS: Final[tuple[str, ...]] = (
    "diagnosis", "primary_diagnosis", "diagnosis_icd10", "diagnosis_date", "diagnosis_details",
    "secondary_diagnoses", "diagnosis_severity", "diagnosis_stage", "diagnosis_laterality",
    "present_illness", "medical_history", "surgical_history", "family_history", "social_history",
    "hospitalizations", "procedures", "discharge_summary",
    "allergy", "risk_factors", "problem_list", "comorbidities", "comorbidities_details",
    "red_flags", "red_flags_notes", "absolute_contraindications", "relative_contraindications",
    "precautions", "safety_thresholds", "escalation_plan", "stroke_specific", "cardiac_specific",
    "medications", "investigation",
    "nutrition", "hydration", "swallowing",
)
REHABILITATION_FIELDS: Final[tuple[str, ...]] = (
    "functional_level", "mobility_status", "baseline_pain", "baseline_function",
    "patient_goals", "clinical_goals", "expected_duration_weeks", "expected_duration_months",
    "modified_rankin_scale", "modified_ashworth_scale", "barthel_index", "borg_dyspnea_baseline",
    "sitting_balance_seconds", "standing_balance_seconds", "transfer_level",
    "walking_distance_meters", "walking_aid", "bladder_status", "caregiver_support",
    "cognition", "adl_status",
)

# The Level-2 tab that shows a field (addendum: History · Medications · Rehabilitation ·
# Monitoring · Outcomes · Investigations · Care Team · Timeline; safety lives in the bar).
FIELD_DOMAIN: Final[dict[str, str]] = {
    **{f: "diagnosis" for f in (
        "diagnosis", "primary_diagnosis", "diagnosis_icd10", "diagnosis_date", "diagnosis_details",
        "secondary_diagnoses", "diagnosis_severity", "diagnosis_stage", "diagnosis_laterality",
    )},
    **{f: "history" for f in (
        "present_illness", "medical_history", "surgical_history", "family_history", "social_history",
        "hospitalizations", "procedures", "discharge_summary", "comorbidities", "comorbidities_details",
        "risk_factors", "problem_list",
    )},
    **{f: "safety" for f in (
        "allergy", "red_flags", "red_flags_notes", "absolute_contraindications", "relative_contraindications",
        "precautions", "safety_thresholds", "escalation_plan", "stroke_specific", "cardiac_specific",
    )},
    "medications": "medications",
    "investigation": "investigations",
    **{f: "nutrition" for f in ("nutrition", "hydration", "swallowing")},
    **{f: "function" for f in (
        "functional_level", "mobility_status", "baseline_pain", "baseline_function",
        "modified_rankin_scale", "modified_ashworth_scale", "barthel_index", "borg_dyspnea_baseline",
        "sitting_balance_seconds", "standing_balance_seconds", "transfer_level",
        "walking_distance_meters", "walking_aid", "bladder_status", "cognition", "adl_status",
    )},
    **{f: "rehabilitation" for f in (
        "patient_goals", "clinical_goals", "expected_duration_weeks", "expected_duration_months", "caregiver_support",
    )},
}

def is_field(code: str) -> bool:
    return code in FIELD_DOMAIN


def vocabulary_payload() -> dict:
    """What the web client reads to stay in step (one source, not a mirror by hand)."""
    return {
        "states": list(CHART_FIELD_STATES),
        "doctor_stated_states": list(DOCTOR_STATED_STATES),
        "value_states": list(VALUE_STATES),
        "reason_required_states": list(REASON_REQUIRED_STATES),
        "sources": list(ENTRY_SOURCES),
        "clinical_fields": list(CLINICAL_FIELDS),
        "rehabilitation_fields": list(REHABILITATION_FIELDS),
        "field_domain": dict(FIELD_DOMAIN),
    }
