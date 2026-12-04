"""A column can exist, be migrated, be populated, and still never reach the client.

That is exactly what happened to the v1054 translations. The migration ran, the
model had the columns, the backfill wrote real Uzbek and Russian titles, and the
response schema declared the fields — but the endpoint builds
`ClinicalCaseResponse(...)` FIELD BY FIELD and nobody added the new ones. The
API returned `title_uz: null` for rows that had a title_uz in the database, and
every card rendered English.

Nothing failed. No exception, no 500, no failing test. The value was dropped one
step before the wire, and the only way it surfaced was reading production JSON
next to a database that said `processed=0` because every row was already done.

This test closes that gap for the whole class: every translated column on the
model must be declared on the schema AND actually passed by the constructor.
"""

import inspect
import re

import pytest

from app.api.endpoints import doctor_education_extra as mod
from app.api.endpoints.doctor_education_extra import ClinicalCaseResponse
from app.models.doctor_clinical_case import DoctorClinicalCase

# Columns the client needs but which are computed per-request, not stored.
_COMPUTED_ONLY = {"is_completed", "is_correct"}
# Stored columns the client has no business seeing.
_SERVER_ONLY = {"is_active", "created_at"}

_TRANSLATION_SUFFIXES = ("_uz", "_ru", "_en")


def _model_columns() -> set[str]:
    return {c.name for c in DoctorClinicalCase.__table__.columns}


def _constructor_kwargs() -> set[str]:
    """Field names actually passed to ClinicalCaseResponse(...) in the endpoint."""
    src = inspect.getsource(mod)
    block = src[src.index("ClinicalCaseResponse(") :]
    # stop at the closing of the call site
    block = block[: block.index("return result")]
    return set(re.findall(r"^\s*(\w+)=", block, flags=re.MULTILINE))


class TestEveryTranslatedColumnReachesTheClient:
    def test_translated_columns_exist_on_the_model(self):
        cols = _model_columns()
        for expected in ("title_uz", "title_ru", "content_uz", "content_ru"):
            assert expected in cols, f"v1054 column {expected} missing from the model"

    @pytest.mark.parametrize(
        "column", sorted(c for c in _model_columns() if c.endswith(_TRANSLATION_SUFFIXES))
    )
    def test_every_translated_column_is_declared_on_the_schema(self, column):
        assert column in ClinicalCaseResponse.model_fields, (
            f"{column} exists on DoctorClinicalCase but the response schema does not "
            "declare it, so the client can never receive it"
        )

    @pytest.mark.parametrize(
        "column", sorted(c for c in _model_columns() if c.endswith(_TRANSLATION_SUFFIXES))
    )
    def test_every_translated_column_is_actually_passed(self, column):
        """The defect this file exists for.

        Declaring the field is not enough — the endpoint constructs the
        response explicitly, so an undeclared kwarg silently defaults to None.
        """
        passed = _constructor_kwargs()
        assert column in passed, (
            f"{column} is declared on ClinicalCaseResponse but NOT passed in "
            "doctor_education_extra; the API will return null for a populated column"
        )

    def test_no_stored_column_is_silently_omitted(self):
        """Catches the next column too, translated or not."""
        expected = _model_columns() - _SERVER_ONLY
        passed = _constructor_kwargs() - _COMPUTED_ONLY
        missing = expected - passed
        assert not missing, (
            f"columns on DoctorClinicalCase never passed to the response: {sorted(missing)}. "
            "Add them to the constructor, or to _SERVER_ONLY with a reason."
        )

    def test_schema_defaults_are_optional_so_old_rows_still_serialise(self):
        for column in ("title_uz", "title_ru", "content_uz", "content_ru"):
            field = ClinicalCaseResponse.model_fields[column]
            assert not field.is_required(), f"{column} must be optional for pre-v1054 rows"

    def test_a_populated_row_serialises_its_translations(self):
        payload = ClinicalCaseResponse(
            id=1,
            case_type="diagnostic_puzzle",
            title="ECG Interpretation",
            title_uz="EKG talqini",
            title_ru="Интерпретация ЭКГ",
            specialty="general",
            difficulty="intermediate",
            content={"question": "?"},
            content_uz=None,
            content_ru=None,
            week_label="2026-W31",
        ).model_dump()
        assert payload["title_uz"] == "EKG talqini"
        assert payload["title_ru"] == "Интерпретация ЭКГ"
