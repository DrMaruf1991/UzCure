"""Plan-generation language defaults to the PATIENT's language, then the CASE's (LANG-1).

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


# LANG-1 (2026-10-12): no fixed house default. With neither a request nor a recorded
# patient language, the CASE decides after ASSESS (source "case"); the language here is
# only provisional: the clinician's own. REWRITTEN (P7, owner 2026-10-12): these tests
# asserted the English master as the provisional fallback; English is never a default,
# so without the clinician's language the request is refused.


def _refused(db, *args):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        _resolve_output_language(db, *args)
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "OUTPUT_LANGUAGE_REQUIRED"


def test_the_case_decides_when_patient_not_found():
    db = _FakeDB(None)
    res = _resolve_output_language(db, None, 999, 1, "uz-cyrl")
    assert res.language is PlanLanguage.UZ_CYRILLIC
    assert res.source == "case"
    _refused(db, None, 999, 1)


def test_the_case_decides_when_patient_has_no_language():
    db = _FakeDB(_patient(None))
    _refused(db, None, 42, 1)
    assert _resolve_output_language(db, None, 42, 1, "ru").language is PlanLanguage.RU
    assert _resolve_output_language(db, None, 42, 1, "ru").source == "case"


def test_no_patient_id_does_not_query_and_the_case_decides():
    db = _FakeDB(_patient("ru"))
    res = _resolve_output_language(db, None, None, 1, "uz")
    assert res.language is PlanLanguage.UZ
    assert res.source == "case"
    assert db.queried is False


@pytest.mark.parametrize("patient", [None, "missing-language", "unrecognised"])
def test_english_is_never_the_default_output_language(patient):
    """P7: no path without an English request, recorded English or an English-speaking
    clinician resolves to English."""
    row = {None: None, "missing-language": _patient(None), "unrecognised": _patient("fr")}[patient]
    db = _FakeDB(row)
    for clinician in (None, "", "xx"):
        _refused(db, None, 42, 1, clinician)
    for clinician, expected in (("ru", PlanLanguage.RU), ("uz", PlanLanguage.UZ),
                                ("uz-cyrl", PlanLanguage.UZ_CYRILLIC), ("en", PlanLanguage.EN)):
        assert _resolve_output_language(db, None, 42, 1, clinician).language is expected


@pytest.mark.parametrize("primary", ["fr", "de-DE", "xx", "kk"])
def test_an_unrecognised_patient_language_is_not_labelled_the_patients_choice(primary):
    """Ledger OM-99 / audit-7 §69: `from_str` maps any unknown tag to Uzbek
    Latin, and the resolver then stamped it `source="patient"`, so the plan said
    the patient chose a language they never recorded. An unrecognised value is
    no patient preference: the case decides (LANG-1) and says so."""
    db = _FakeDB(_patient(primary))
    res = _resolve_output_language(db, None, 42, 1, "ru")
    assert res.language is PlanLanguage.RU
    assert res.source == "case"
