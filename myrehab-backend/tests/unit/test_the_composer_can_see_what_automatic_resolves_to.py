"""A default the doctor cannot see is a default they cannot consent to.

Production job 28bcc48c (2026-09-07) recorded its language chain as:

    requested: null      source: "patient"      resolved: "uz"

The composer's language selector defaults to "automatic", which sends no
`output_language`; the server then resolves from the patient record. The doctor
wrote a case in Uzbek Cyrillic and received a plan in Uzbek Latin, and nothing
on the screen could have told them that would happen, because the roster the
composer reads carried no language at all.

The roster now carries it, so the screen can name the language before the
doctor presses Generate rather than after a five-minute generation.
"""

from __future__ import annotations

from app.api.endpoints.doctor_patient import PatientSummary


def test_the_roster_contract_carries_the_patients_language():
    assert "primary_language" in PatientSummary.model_fields


def test_it_is_optional_so_a_patient_without_one_still_lists():
    summary = PatientSummary.model_validate(
        {
            "patient_id": 1,
            "patient_user_id": 2,
            "name": "x",
            "phone": "+998",
            "diagnosis": None,
            "assignment_role": "primary",
            "assigned_at": "2026-09-07T00:00:00+00:00",
        }
    )
    assert summary.primary_language is None


def test_it_is_carried_through_when_present():
    summary = PatientSummary.model_validate(
        {
            "patient_id": 1,
            "patient_user_id": 2,
            "name": "x",
            "phone": "+998",
            "diagnosis": None,
            "assignment_role": "primary",
            "assigned_at": "2026-09-07T00:00:00+00:00",
            "primary_language": "uz-cyrl",
        }
    )
    assert summary.primary_language == "uz-cyrl"


def test_the_roster_route_actually_fills_it():
    """The field existing is not the fix; the route populating it is."""
    from pathlib import Path

    source = Path("app/api/endpoints/doctor_patient.py").read_text(encoding="utf-8")
    # The CONSTRUCTOR call, not the class definition that shares the name.
    call = source.index("            PatientSummary(")
    build = source[call : call + 900]
    assert "primary_language=" in build, build[:400]
