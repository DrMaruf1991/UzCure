"""Plan-generation language defaults to the PATIENT's language.

The plan is written for the patient, so when the request omits `output_language`
the server must generate in `patient.primary_language` — not a fixed house
default and not the doctor's UI language. An explicit request value always wins.
These unit-test the resolver directly with a fake session (no Postgres needed).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.features.plan_generation.api.routes import _resolve_output_language
from app.features.plan_generation.domain import PlanLanguage


class _FakeQuery:
    def __init__(self, result):
        self._result = result

    def filter(self, *a, **k):
        return self

    def first(self):
        return self._result


class _FakeDB:
    """Returns a fixed patient (or None) for any query()."""

    def __init__(self, patient):
        self._patient = patient
        self.queried = False

    def query(self, _model):
        self.queried = True
        return _FakeQuery(self._patient)


def _patient(lang):
    return SimpleNamespace(id=42, clinic_id=1, primary_language=lang)


def test_explicit_request_wins_and_skips_patient_lookup():
    db = _FakeDB(_patient("uz"))
    res = _resolve_output_language(db, "english", 42, 1)
    assert res.language is PlanLanguage.EN
    assert res.source == "request"
    # An explicit choice must not even hit the DB.
    assert db.queried is False


@pytest.mark.parametrize(
    "primary,expected",
    [
        ("ru", PlanLanguage.RU),
        ("uz", PlanLanguage.UZ),
        ("en", PlanLanguage.EN),
        ("uz-cyrl", PlanLanguage.UZ_CYRILLIC),
    ],
)
def test_defaults_to_patient_language_when_request_omits_it(primary, expected):
    db = _FakeDB(_patient(primary))
    res = _resolve_output_language(db, None, 42, 1)
    assert res.language is expected
    assert res.source == "patient"
    assert db.queried is True


def test_falls_back_to_uz_when_patient_not_found():
    db = _FakeDB(None)
    res = _resolve_output_language(db, None, 999, 1)
    assert res.language is PlanLanguage.UZ
    assert res.source == "default"


def test_falls_back_to_uz_when_patient_has_no_language():
    db = _FakeDB(_patient(None))
    res = _resolve_output_language(db, None, 42, 1)
    assert res.language is PlanLanguage.UZ
    assert res.source == "default"


def test_no_patient_id_does_not_query_and_uses_default():
    db = _FakeDB(_patient("ru"))
    res = _resolve_output_language(db, None, None, 1)
    assert res.language is PlanLanguage.UZ
    assert res.source == "default"
    assert db.queried is False
