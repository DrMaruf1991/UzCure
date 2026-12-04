"""Patient education/news endpoint hardening tests."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import ProgrammingError

from app.api.endpoints import patient_education, patient_education_news


class _FakeDB:
    def query(self, *args, **kwargs):
        raise ProgrammingError("SELECT ...", {}, Exception("missing relation"))


def _patient_user(user_id: int = 15):
    return SimpleNamespace(id=user_id, role="patient")


def test_patient_learning_routes_exist():
    routes = {r.path for r in patient_education_news.router.routes}
    assert "/patient/learning/cards" in routes
    assert "/patient/learning/cards/{card_id}/read" in routes
    assert "/patient/learning/history" in routes
    assert "/patient/learning/cards/read-state/sync" in routes
    assert "/patient/learning/cards/{card_id}/reaction" in routes
    assert "/patient/learning/history/{card_id}" in routes
    assert "/patient/learning/stats" in routes


def test_patient_learning_cards_returns_503_on_missing_table(monkeypatch):
    monkeypatch.setattr(
        patient_education_news,
        "_get_patient_or_404",
        lambda db, user_id, clinic_id: SimpleNamespace(id=1),
    )

    def _raise_programming_error(db, patient_id, patient_ctx=None, slot=None, limit=10):
        raise ProgrammingError("SELECT ...", {}, Exception("missing relation"))

    monkeypatch.setattr(
        patient_education_news,
        "get_patient_education_cards_with_pipeline",
        _raise_programming_error,
    )

    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None

    with pytest.raises(HTTPException) as exc:
        patient_education_news.fetch_education_cards(
            limit=10,
            db=db,
            current_user=_patient_user(),
            clinic_id=1,
        )

    assert exc.value.status_code == 503
    assert "not migrated" in exc.value.detail


def test_patient_education_registry_returns_empty_on_missing_table(monkeypatch):
    """FIX (2026-04-19): endpoint now returns an empty EducationListResponse
    instead of 503 when the education_registry table is unreachable. Blocking
    the patient from the learning page on a data-plumbing problem (missing seeds,
    legacy column type, etc.) is worse than showing an empty state.
    """
    monkeypatch.setattr(
        patient_education,
        "get_patient_from_user",
        lambda db, user, clinic_id: SimpleNamespace(id=1),
    )
    monkeypatch.setattr(
        patient_education,
        "get_patient_context_plan",
        lambda db, patient_id, clinic_id: None,
    )

    response = patient_education.get_education_content(
        category=None,
        lang="en",
        current_user=_patient_user(),
        db=_FakeDB(),
        clinic_id=1,
    )

    assert response.total == 0
    assert response.mandatory_count == 0
    assert response.entries == []
    assert response.categories == []


class _NotImplementedDB:
    """DB stub that mimics PostgreSQL ARRAY.overlap failing on a non-array column.

    Crucially, ``_array_ops_supported`` has to initially return True for this
    path to be exercised. The fallback then catches NotImplementedError and
    falls back to Python filtering (which this stub also raises for, ultimately
    surfacing as empty content rather than 503).
    """

    def query(self, *args, **kwargs):
        raise NotImplementedError("ARRAY.overlap is not supported on this backend")

    def rollback(self):
        return None

    def get_bind(self):
        dialect = SimpleNamespace(name="postgresql")
        return SimpleNamespace(dialect=dialect)


def test_patient_education_falls_back_gracefully_on_not_implemented(monkeypatch):
    """FIX (2026-04-19): NotImplementedError from PG ARRAY ops on a legacy column
    now falls back to Python-side filtering instead of raising 503.
    The stub here raises NotImplementedError on every query — both the DB-side
    and Python-side paths — so the outer safety net returns empty content.
    """
    monkeypatch.setattr(
        patient_education,
        "get_patient_from_user",
        lambda db, user, clinic_id: SimpleNamespace(id=1),
    )
    monkeypatch.setattr(
        patient_education,
        "get_patient_context_plan",
        lambda db, patient_id, clinic_id: None,
    )

    response = patient_education.get_education_content(
        category=None,
        lang="uz",
        current_user=_patient_user(),
        db=_NotImplementedDB(),
        clinic_id=1,
    )

    assert response.total == 0
    assert response.entries == []


def test_patient_education_falls_back_to_python_filtering_when_array_ops_unavailable(monkeypatch):
    fake_patient = SimpleNamespace(id=1)
    fake_plan = SimpleNamespace(current_phase_number=2, diagnosis_icd_code="M17.1")

    monkeypatch.setattr(
        patient_education,
        "get_patient_from_user",
        lambda db, user, clinic_id: fake_patient,
    )
    monkeypatch.setattr(
        patient_education,
        "get_patient_context_plan",
        lambda db, patient_id, clinic_id: fake_plan,
    )
    monkeypatch.setattr(patient_education, "_array_ops_supported", lambda db: False)
    monkeypatch.setattr(
        patient_education,
        "build_patient_education_profile",
        lambda _db, _patient, _plan: patient_education.PatientEducationProfile(
            condition_codes=("M17", "M17.1"),
            diagnoses=(),
            comorbidities=(),
            medications=(),
            allergies=(),
            abnormal_labs=(),
            recovery_phase="2",
        ),
    )

    matching = SimpleNamespace(
        id=1,
        education_id="EDU-MATCH-001",
        title_en="Match",
        title_ru=None,
        title_uz=None,
        content_en="ok",
        content_ru=None,
        content_uz=None,
        category="condition",
        is_mandatory=True,
        cognitive_level="STANDARD",
        evidence_source=None,
        evidence_tier=2,
        conditions_icd10=["M17", "M17.1"],
        phases=["2"],
    )
    not_matching = SimpleNamespace(
        id=2,
        education_id="EDU-NOMATCH-001",
        title_en="NoMatch",
        title_ru=None,
        title_uz=None,
        content_en="skip",
        content_ru=None,
        content_uz=None,
        category="condition",
        is_mandatory=False,
        cognitive_level="STANDARD",
        evidence_source=None,
        evidence_tier=2,
        conditions_icd10=["I10"],
        phases=["3"],
    )

    query_chain = MagicMock()
    query_chain.filter.return_value = query_chain
    query_chain.order_by.return_value = query_chain
    # First all() call: entries. Second all() call: read_progress (empty — no prior reads).
    query_chain.all.side_effect = [[matching, not_matching], []]

    db = MagicMock()
    db.query.return_value = query_chain

    response = patient_education.get_education_content(
        category=None,
        lang="en",
        limit=None,
        offset=0,
        current_user=_patient_user(),
        db=db,
        clinic_id=1,
    )

    assert response.total == 1
    assert response.entries[0].education_id == "EDU-MATCH-001"


def test_mark_education_read_persists_progress(monkeypatch):
    fake_patient = SimpleNamespace(id=1)
    fake_entry = SimpleNamespace(id=10, education_id="EDU-KNEE-001")

    monkeypatch.setattr(
        patient_education,
        "get_patient_from_user",
        lambda db, user, clinic_id: fake_patient,
    )

    entry_query = MagicMock()
    entry_query.filter.return_value.first.return_value = fake_entry

    progress_query = MagicMock()
    progress_query.filter.return_value.first.return_value = None

    mock_db = MagicMock()
    mock_db.query.side_effect = [entry_query, progress_query]

    response = patient_education.mark_education_read(
        education_id="EDU-KNEE-001",
        current_user=_patient_user(),
        db=mock_db,
        clinic_id=1,
    )

    assert response.status == "success"
    assert mock_db.add.called
    added_progress = mock_db.add.call_args[0][0]
    assert added_progress.patient_id == 1
    assert added_progress.education_entry_id == 10
    assert added_progress.read_count == 1
    mock_db.commit.assert_called_once()


def test_get_patient_conditions_uses_diagnosis_icd_code():
    plan = SimpleNamespace(diagnosis_icd_code="M17.1, I10")

    conditions = patient_education.get_patient_conditions(patient=SimpleNamespace(id=1), plan=plan)

    assert "M17.1" in conditions
    assert "M17" in conditions
    assert "I10" in conditions


def test_get_patient_context_plan_prioritizes_active_plan():
    active = SimpleNamespace(status="active", updated_at=None)
    approved = SimpleNamespace(status="approved", updated_at=None)

    query_chain = MagicMock()
    query_chain.filter.return_value.order_by.return_value.all.return_value = [approved, active]

    db = MagicMock()
    db.query.return_value = query_chain

    selected = patient_education.get_patient_context_plan(db, patient_id=1, clinic_id=1)

    assert selected.status == "active"
