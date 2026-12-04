"""Server-owned retraction limitation is localized without modifying source quotations."""
from copy import deepcopy
import pytest
from app.features.plan_generation.application.review_localization import localized_review_result, review_detail

ORIGINAL = "Source retraction checks are limited to supplied publication metadata and the local registry. Current worldwide retraction status is not independently certified; Doctor review is required."

@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-Cyrl"])
def test_retraction_limitation_has_truthful_localized_detail(language):
    original = {"output_language": language, "findings": [{"finding_id": "stable-id", "code": "EVIDENCE_RETRACTION_STATUS_LIMITED", "detail": ORIGINAL, "claim_path": None, "subject": "Verbatim original source"}], "case_facts": [{"source_quote": "Verbatim original source"}]}
    before = deepcopy(original)
    projected = localized_review_result(original)
    expected = review_detail("EVIDENCE_RETRACTION_STATUS_LIMITED", language)
    assert expected is not None
    assert projected["findings"][0]["detail"] == expected
    assert projected["findings"][0]["detail_language"] == language
    if language != "en": assert expected != ORIGINAL
    assert projected["findings"][0]["finding_id"] == "stable-id"
    assert projected["findings"][0]["subject"] == "Verbatim original source"
    assert projected["case_facts"] == original["case_facts"]
    assert original == before

def test_unknown_detail_is_never_declared_translated():
    result = {"output_language": "ru", "findings": [{"code": "UNKNOWN_CLINICAL_DETAIL", "detail": ORIGINAL}]}
    assert localized_review_result(result) == result
