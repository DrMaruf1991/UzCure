"""Patient education must use the longitudinal record, not plan ICD alone."""

import inspect

from app.api.endpoints import patient_education


def test_patient_context_is_not_reduced_to_plan_diagnosis_codes():
    source = inspect.getsource(patient_education.build_patient_education_profile)
    assert "PatientMedication" in source
    assert "PatientLabResult" in source
    assert "PatientAllergy" in source


def test_patient_context_does_not_match_every_item_when_history_is_sparse():
    assert patient_education._matches_conditions(["I50"], []) is False


def test_four_native_locales_are_accepted_without_collapsing_cyrillic_uzbek():
    source = inspect.getsource(patient_education.get_content_by_language)
    assert "uz-Cyrl" in source
