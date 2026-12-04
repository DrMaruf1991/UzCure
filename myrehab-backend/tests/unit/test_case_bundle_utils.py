"""Tests for L-4 defensive helper `safe_lower`."""

from app.services.rehab.case_bundle_utils import safe_lower


def test_safe_lower_none_returns_empty():
    assert safe_lower(None) == ""


def test_safe_lower_string_lowercases():
    assert safe_lower("STROKE") == "stroke"


def test_safe_lower_dict_uses_name_field():
    assert safe_lower({"name": "Stroke", "icd10": "I63"}) == "stroke"


def test_safe_lower_dict_falls_back_to_condition_field():
    assert safe_lower({"condition": "CKD Stage 3"}) == "ckd stage 3"


def test_safe_lower_dict_falls_back_to_text_field():
    assert safe_lower({"text": "HTN + T2DM"}) == "htn + t2dm"


def test_safe_lower_dict_without_known_fields_returns_empty():
    assert safe_lower({"foo": "bar"}) == ""


def test_safe_lower_list_of_strings_joins_and_lowers():
    assert safe_lower(["Stroke", "HTN"]) == "stroke htn"


def test_safe_lower_list_of_dicts():
    assert safe_lower([{"name": "Stroke"}, {"name": "DM"}]) == "stroke dm"


def test_safe_lower_mixed_list():
    assert safe_lower(["STROKE", {"name": "CKD"}, None]) == "stroke ckd "


def test_safe_lower_integer_coerced_to_str():
    assert safe_lower(42) == "42"


def test_safe_lower_does_not_raise_on_weird_shapes():
    # The whole point: the previous bug was `.lower()` on a dict crashing the
    # pipeline. safe_lower must never raise.
    for weird in [{}, [], (), 0, 0.5, False, object()]:
        safe_lower(weird)
