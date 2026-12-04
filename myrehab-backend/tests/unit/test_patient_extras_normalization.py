"""Unit tests for the pure list-cleaning helpers in `patient_repo`.

No DB. These guard the normalization that feeds `_load_extras` —
comorbidities (List[str]), baseline medications (List[dict] with a `name`/
`drug_name` key), and active patient-medication drug names — into the lowercased,
deduped lists the safety path consumes.
"""

from __future__ import annotations

from app.features.plan_generation.infrastructure.patient_repo import (
    _clean_terms,
    _dedupe,
    _extract_med_names,
)


def test_clean_terms_list_lowercases_and_dedupes() -> None:
    assert _clean_terms(["Hypertension", "hypertension", " Diabetes "]) == [
        "hypertension",
        "diabetes",
    ]


def test_clean_terms_comma_string() -> None:
    assert _clean_terms("Asthma, COPD , asthma") == ["asthma", "copd"]


def test_clean_terms_none_and_blank() -> None:
    assert _clean_terms(None) == []
    assert _clean_terms("") == []
    assert _clean_terms(["", "  "]) == []


def test_extract_med_names_dict_name_key() -> None:
    meds = [
        {"name": "Warfarin", "dose": "5mg"},
        {"drug_name": "Aspirin"},
        {"name": "warfarin"},  # duplicate, different case
    ]
    assert _extract_med_names(meds) == ["warfarin", "aspirin"]


def test_extract_med_names_plain_strings() -> None:
    assert _extract_med_names(["Ibuprofen", "ibuprofen"]) == ["ibuprofen"]


def test_extract_med_names_missing_key_skipped() -> None:
    assert _extract_med_names([{"dose": "5mg"}, {"name": "Lisinopril"}]) == ["lisinopril"]


def test_extract_med_names_none() -> None:
    assert _extract_med_names(None) == []


def test_dedupe_preserves_order() -> None:
    assert _dedupe(["a", "b", "a", "c", "b"]) == ["a", "b", "c"]
