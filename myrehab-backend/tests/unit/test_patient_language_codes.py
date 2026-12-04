"""A patient must be recordable in every language a plan can be written in.

`app/schemas/patient.py` hardcoded `^(en|ru|uz)$` in three separate places. That
made "uz-cyrl" unrepresentable on a patient:

  * WRITE — PATCH/PUT /api/patients/{id} with primary_language="uz-cyrl" returned
    HTTP 422 (reproduced live on prod, 2026-07-26).
  * READ  — the same pattern sits on the RESPONSE model, so had such a row ever
    existed, serializing it would have raised and 500'd the endpoint.

Because plan-generation falls back to `patient.primary_language` when the request
omits a language (api/routes.py::_resolve_output_language), an Uzbek-Cyrillic
patient could never receive an Uzbek-Cyrillic plan by default — only by the doctor
manually overriding the language on every single generation.

The set now comes from `STORABLE_LANGUAGE_CODES`, so the schema cannot drift from
the languages the system actually supports.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.language_utils import (
    STORABLE_LANGUAGE_CODES,
    normalize_language,
)
from app.features.plan_generation.domain import PlanLanguage
from app.schemas.patient import (
    PatientPatchRequest,
    PatientPutRequest,
    PatientResponse,
)

_WRITE_MODELS = (PatientPatchRequest, PatientPutRequest)


def _write(model, lang):
    if model is PatientPutRequest:
        return model(name="Test Patient", phone="+998901234502", primary_language=lang)
    return model(primary_language=lang)


@pytest.mark.parametrize("code", STORABLE_LANGUAGE_CODES)
@pytest.mark.parametrize("model", _WRITE_MODELS)
def test_every_storable_code_is_writable(model, code):
    assert _write(model, code).primary_language == code


@pytest.mark.parametrize("code", STORABLE_LANGUAGE_CODES)
def test_every_storable_code_is_serializable_on_the_response(code):
    """The response model must never 500 on a language the DB can hold."""
    assert PatientResponse(id=1, primary_language=code).primary_language == code


def test_uzbek_cyrillic_specifically_is_accepted():
    """The exact request that returned HTTP 422 on production."""
    assert _write(PatientPatchRequest, "uz-cyrl").primary_language == "uz-cyrl"
    assert PatientResponse(id=1, primary_language="uz-cyrl").primary_language == "uz-cyrl"


@pytest.mark.parametrize("junk", ["klingon", "uzz", "e", "uz-latn", "UZ-CYRL", "uz_cyrl", ""])
def test_unknown_codes_are_still_rejected(junk):
    """Widening the set must not turn the field into a free-text column."""
    with pytest.raises(ValidationError):
        _write(PatientPatchRequest, junk)


def test_every_storable_code_round_trips_to_a_plan_language():
    """A stored patient language must resolve to the plan language it names.

    This is the property that actually matters: plan generation reads this exact
    column when the request omits output_language.
    """
    for code in STORABLE_LANGUAGE_CODES:
        assert PlanLanguage.from_str(code).value == code


def test_every_plan_language_is_storable_on_a_patient():
    """No plan language may exist that a patient cannot be recorded as."""
    for lang in PlanLanguage:
        assert lang.value in STORABLE_LANGUAGE_CODES


def test_script_variants_still_fold_to_a_base_ui_locale():
    """UI/SMS message tables are keyed by base locale — uz-cyrl must not leak in."""
    assert normalize_language("uz-cyrl") == "uz"
    for code in STORABLE_LANGUAGE_CODES:
        assert normalize_language(code) in {"en", "ru", "uz"}
