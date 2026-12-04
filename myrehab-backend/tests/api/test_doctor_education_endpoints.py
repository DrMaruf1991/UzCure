"""Doctor education endpoint regression tests."""

from types import SimpleNamespace
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import ProgrammingError

from app.api.endpoints import doctor_education
from app.schemas.education import DoctorStudyStatResponse


class _FakeDB:
    pass


def _doctor_user(user_id: int = 7):
    return SimpleNamespace(id=user_id, role="doctor")


def _scoped(monkeypatch):
    # Changed 2026-09-17 (backend-o4-myhub-specialty-scoping): the content endpoints
    # resolve the doctor's specialty scope instead of a bare profile id.
    monkeypatch.setattr(
        doctor_education,
        "_require_scope",
        lambda db, current_user: SimpleNamespace(doctor=SimpleNamespace(id=11)),
    )


def test_doctor_education_routes_exist():
    def paths(router):
        found = set()
        for route in router.routes:
            if hasattr(route, "path"):
                found.add(route.path)
            elif getattr(route, "original_router", None) is not None:
                found.update(paths(route.original_router))
        return found
    routes = paths(doctor_education.router)
    assert "/doctor/education/journal-feed" in routes
    assert "/doctor/education/journal-feed/{feed_id}/read" in routes
    assert "/doctor/education/board-questions" in routes
    assert "/doctor/education/board-questions/{question_id}/answer" in routes
    assert "/doctor/education/stats" in routes


def test_fetch_study_stats_returns_503_on_missing_table(monkeypatch):
    def _raise_programming_error(db, doctor_id):
        raise ProgrammingError("SELECT ...", {}, Exception("missing relation"))

    monkeypatch.setattr(doctor_education, "get_doctor_study_stats", _raise_programming_error)
    monkeypatch.setattr(doctor_education, "_resolve_doctor_profile_id", lambda db, current_user, clinic_id: 11)

    with pytest.raises(HTTPException) as exc:
        doctor_education.fetch_study_stats(db=_FakeDB(), current_user=_doctor_user(), clinic_id=1)

    assert exc.value.status_code == 503
    assert "not migrated" in exc.value.detail


def test_doctor_study_stat_schema_alias_mapping():
    model_like = SimpleNamespace(
        id=1,
        doctor_id=7,
        streak_days=5,
        total_answered=14,
        accuracy_percent=71.4,
        weakest_topic="cardio",
        last_study_date=None,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )

    parsed = DoctorStudyStatResponse.model_validate(model_like, from_attributes=True)

    assert parsed.study_streak_days == 5
    assert parsed.questions_answered == 14
    assert parsed.accuracy_percent == 71.4


def test_answer_board_question_supports_legacy_model_fields(monkeypatch):
    _scoped(monkeypatch)

    model_like = SimpleNamespace(
        answered_correctly=True,
        correct_answer="B",
        explanation_en="Because guideline X applies",
    )

    monkeypatch.setattr(
        doctor_education,
        "submit_board_question_answer",
        lambda db, question_id, doctor_id, selected_option, scope: model_like,
    )

    response = doctor_education.answer_board_question(
        question_id=123,
        request=SimpleNamespace(selected_option="B"),
        db=_FakeDB(),
        current_user=_doctor_user(),
        clinic_id=1,
    )

    assert response.is_correct is True
    assert response.correct_option == "B"


def test_fetch_board_questions_maps_legacy_option_payload(monkeypatch):
    _scoped(monkeypatch)

    model_like = SimpleNamespace(
        id=3,
        doctor_id=11,
        specialty="ortho",
        question_text_en="What is first-line care?",
        options={"A": "Option A", "B": "Option B", "C": "Option C", "D": "Option D"},
        correct_answer="B",
        explanation_en="Evidence supports option B",
        is_answered=False,
        answered_correctly=None,
        created_at=datetime.now(timezone.utc),
    )

    monkeypatch.setattr(
        doctor_education,
        "get_doctor_board_questions",
        lambda db, doctor_id, limit, scope: [model_like],
    )

    response = doctor_education.fetch_board_questions(
        limit=5,
        db=_FakeDB(),
        current_user=_doctor_user(),
        clinic_id=1,
    )

    assert len(response) == 1
    assert response[0].question_en == "What is first-line care?"
    assert response[0].option_b_en == "Option B"
    assert response[0].correct_option == "B"


def test_fetch_board_questions_accepts_dict_payload(monkeypatch):
    _scoped(monkeypatch)

    model_like = {
        "id": 9,
        "doctor_id": 11,
        "specialty": "ortho",
        "question_text_en": "Best next step?",
        "options": {"A": "Observe", "B": "Treat", "C": "Refer", "D": "Discharge"},
        "correct_answer": "C",
        "created_at": datetime.now(timezone.utc),
    }

    monkeypatch.setattr(
        doctor_education,
        "get_doctor_board_questions",
        lambda db, doctor_id, limit, scope: [model_like],
    )

    response = doctor_education.fetch_board_questions(
        limit=5,
        db=_FakeDB(),
        current_user=_doctor_user(),
        clinic_id=1,
    )

    assert len(response) == 1
    assert response[0].id == 9
    assert response[0].question_en == "Best next step?"
    assert response[0].option_c_en == "Refer"
    assert response[0].correct_option == "C"


