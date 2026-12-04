"""The closed vocabulary of an assessed case fact's category.

WHY A CLOSED VOCABULARY. Layer 1 used to name each fact's category in free
text. Three consumers then guessed from those words: the case budget counted
medications, comorbidities and contraindications by string prefix; the
privacy quarantine dropped a fact only when its free category happened to
equal the name of a quarantined field; and the review screen grouped facts by
an English keyword table, so every Russian or Uzbek category fell to "Other".
A free string is guessed at wherever it is read. A code is read.

WHERE THE CODES COME FROM. They are the sections of the HL7 FHIR International
Patient Summary (IPS STU2, the realization of ISO/EN 17269:2019), not a list
invented here, with two documented refinements:

- the IPS Problem List is split into ``index_condition`` (the condition this
  rehabilitation addresses) and ``comorbidity`` (every other current
  problem), because the rehabilitation plan is written for the first and must
  stay safe for the second;
- ``demographics`` holds the IPS header's clinically relevant subject data
  (age, sex), and ``identifier`` holds anything that identifies the person
  (name, contact, address, identity number, exact date of birth). An
  identifier fact is never forwarded: the pipeline withholds it before any
  downstream stage (candidate_pipeline._quarantine_identifiers).

This is a record taxonomy, not a clinical rule: it decides where a fact is
filed and shown, never what is done about it.

Labels for the review screen live in the web locale files
(planFactCat_<code>); the web copy of this list is checked against this
module by apps/web/scripts/check-plan-payload-coverage.mjs.
"""

from __future__ import annotations

# code -> (IPS STU2 section it realizes, what belongs under it)
FACT_CATEGORY_SECTIONS: dict[str, tuple[str, str]] = {
    "demographics": ("Patient (header)", "age, sex"),
    "index_condition": ("Problem List", "the condition this rehabilitation addresses, its mechanism and course"),
    "comorbidity": ("Problem List", "every other current problem"),
    "past_problem": ("History of Past Problems", "resolved or inactive conditions"),
    "allergy": ("Allergies and Intolerances", "allergies and intolerances with their reactions"),
    "medication": ("Medication Summary", "current medicines, doses, schedules"),
    "immunization": ("Immunizations", "immunization status"),
    "diagnostic_result": ("Diagnostic Results", "laboratory, imaging, test and scale results"),
    "vital_sign": ("Vital Signs", "blood pressure, heart rate, oxygen saturation, temperature, weight"),
    "procedure": ("History of Procedures", "surgery and other procedures"),
    "medical_device": ("Medical Devices", "implants, aids, oxygen, orthoses"),
    "functional_status": ("Functional Status", "mobility, transfers, balance, activities of daily living, assistance"),
    "alert": ("Alerts", "precautions, restrictions, contraindications, risks such as falls"),
    "plan_of_care": ("Plan of Care", "orders and care already planned, prior rehabilitation"),
    "patient_story": ("Patient Story", "the patient's goals, preferences, what matters to them"),
    "social_history": ("Social History", "home, living situation, support, occupation, tobacco, alcohol"),
    "pregnancy": ("History of Pregnancy", "pregnancy status"),
    "advance_directive": ("Advance Directives", "advance directives and consents"),
    "identifier": ("Patient (header)", "name, contact, address, identity number, exact date of birth"),
}

FACT_CATEGORIES: tuple[str, ...] = tuple(FACT_CATEGORY_SECTIONS)
IDENTIFIER_CATEGORY = "identifier"


def category_schema_description() -> str:
    """The one line the model reads in the fact schema."""
    return "IPS section of the fact: " + "; ".join(
        f"{code} ({content})" for code, (_, content) in FACT_CATEGORY_SECTIONS.items()
    ) + ". An identifier fact is withheld from the plan."
