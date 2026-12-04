from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from typing import List, Optional
from app.db.database import get_db
from app.api.deps import require_role, get_current_clinic_id
from app.models.doctor import Doctor
from app.models.user import User
from app.schemas.education import (
    DoctorJournalFeedResponse,
    DoctorBoardQuestionResponse,
    SubmitAnswerRequest,
    SubmitAnswerResponse,
    DoctorStudyStatResponse,
)
from app.services.education_news_service import (
    get_doctor_journal_feed_with_pipeline,
    mark_journal_read,
    set_journal_saved,
    get_doctor_board_questions,
    submit_board_question_answer,
    get_doctor_study_stats,
)
from app.services.myhub_scope import SpecialtyScope, require_specialty_scope
from app.services.notification_reading import reader_language
from app.services.served_locale import serve_uzbek_fields, served_locale

router = APIRouter(prefix="/doctor/education")


def _resolve_doctor_profile_id(db: Session, current_user: User, clinic_id: int) -> int:
    """Resolve the Doctor.id for education endpoints.

    Education resources (journal feed, board questions, study stats) are
    personal learning material keyed off the doctor's profile + specialty —
    not clinic-tenant data. Requiring an ACTIVE membership in the caller's
    current clinic locked out legitimate doctors who:
      - were between clinic assignments (old membership ended, new one
        not yet approved),
      - had a pending membership request in the current clinic, or
      - were logged into a clinic context where they are only a
        collaborator via another table.

    We now gate on the Doctor profile alone and treat membership as a
    soft signal. The 403 is reserved for the hard case of no Doctor
    row at all (``require_role("doctor")`` on the endpoint already
    blocks non-doctor roles).
    """
    doctor = db.query(Doctor).filter(Doctor.user_id == int(current_user.id)).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor profile not found")
    return int(doctor.id)


def _require_scope(db: Session, current_user: User) -> SpecialtyScope:
    """MyHub content is scoped to the doctor's verified specialty (app/services/myhub_scope.py).

    404 without a Doctor profile, 409 ``verified_specialty_required`` while the
    specialty is not confirmed — the same answer as GET /api/eb-feed/feed.
    """
    return require_specialty_scope(db, int(current_user.id))


def _reader_locale(db: Session, current_user: User, request: Optional[Request]) -> str:
    """S10: the reader's locale, decided here (Accept-Language, else preference)."""
    header = request.headers.get("accept-language") if request is not None else None
    return served_locale(reader_language(db, int(current_user.id), header))


def _served(feed: object, locale: str) -> dict:
    """One journal item in the reader's locale, naming it (`served_locale`)."""
    return serve_uzbek_fields(
        DoctorJournalFeedResponse.model_validate(feed).model_dump(), locale
    )


def _field(payload: object, key: str, default=None):
    if isinstance(payload, dict):
        return payload.get(key, default)
    return getattr(payload, key, default)


def _normalize_board_question(question: object) -> DoctorBoardQuestionResponse:
    options = _field(question, "options", {}) or {}
    return DoctorBoardQuestionResponse(
        id=_field(question, "id"),
        doctor_id=_field(question, "doctor_id"),
        specialty=_field(question, "specialty", None),
        scenario_en=_field(question, "scenario_en", None),
        scenario_ru=_field(question, "scenario_ru", None),
        scenario_uz=_field(question, "scenario_uz", None),
        question_en=_field(question, "question_en", None)
        or _field(question, "question_text_en", None),
        question_ru=_field(question, "question_ru", None)
        or _field(question, "question_text_ru", None),
        question_uz=_field(question, "question_uz", None)
        or _field(question, "question_text_uz", None),
        option_a_en=_field(question, "option_a_en", None) or options.get("A"),
        option_b_en=_field(question, "option_b_en", None) or options.get("B"),
        option_c_en=_field(question, "option_c_en", None) or options.get("C"),
        option_d_en=_field(question, "option_d_en", None) or options.get("D"),
        option_a_ru=_field(question, "option_a_ru", None) or options.get("A_ru"),
        option_b_ru=_field(question, "option_b_ru", None) or options.get("B_ru"),
        option_c_ru=_field(question, "option_c_ru", None) or options.get("C_ru"),
        option_d_ru=_field(question, "option_d_ru", None) or options.get("D_ru"),
        option_a_uz=_field(question, "option_a_uz", None) or options.get("A_uz"),
        option_b_uz=_field(question, "option_b_uz", None) or options.get("B_uz"),
        option_c_uz=_field(question, "option_c_uz", None) or options.get("C_uz"),
        option_d_uz=_field(question, "option_d_uz", None) or options.get("D_uz"),
        correct_option=_field(question, "correct_option", None)
        or _field(question, "correct_answer", None),
        explanation_en=_field(question, "explanation_en", None),
        explanation_ru=_field(question, "explanation_ru", None),
        explanation_uz=_field(question, "explanation_uz", None),
        pmid_reference=_field(question, "pmid_reference", None),
        difficulty_proxy=_field(question, "difficulty_proxy", 1),
        # v4: generation metadata
        generation_reason=_field(question, "generation_reason", None),
        slot_label=_field(question, "slot_label", None),
        reference=_field(question, "reference", None),
        high_yield_pearl=_field(question, "high_yield_pearl", None),
        high_yield_pearl_ru=_field(question, "high_yield_pearl_ru", None),
        high_yield_pearl_uz=_field(question, "high_yield_pearl_uz", None),
        domain=_field(question, "domain", None),
        topic_tags=_field(question, "topic_tags", None),
        is_answered=bool(_field(question, "is_answered", False)),
        is_correct=_field(question, "is_correct", None)
        if _field(question, "is_correct", None) is not None
        else _field(question, "answered_correctly", None),
        answered_at=_field(question, "answered_at", None),
        created_at=_field(question, "created_at"),
    )


@router.get("/journal-feed", response_model=List[DoctorJournalFeedResponse])
def fetch_journal_feed(
    request: Request,
    specialty: str = None,
    limit: int = 20,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("doctor")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    scope = _require_scope(db, current_user)
    doctor = scope.doctor
    # Resolve doctor's country for formulary lookups
    country = getattr(doctor, "country", None)

    try:
        feed = get_doctor_journal_feed_with_pipeline(
            db,
            int(doctor.id),
            specialty,
            country=country,
            limit=limit,
            scope=scope,
        )
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Doctor education tables are not migrated yet")
    locale = _reader_locale(db, current_user, request)
    return [_served(item, locale) for item in feed]


@router.post("/journal-feed/{feed_id}/read", response_model=DoctorJournalFeedResponse)
def read_journal_feed(
    feed_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("doctor")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    scope = _require_scope(db, current_user)
    try:
        feed = mark_journal_read(db, feed_id, int(scope.doctor.id), scope=scope)
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Doctor education tables are not migrated yet")
    if not feed:
        raise HTTPException(status_code=404, detail="Feed not found or not belonging to doctor")
    return _served(feed, _reader_locale(db, current_user, request))


def _save_journal_item(
    db: Session, current_user: User, feed_id: int, saved: bool, request: Optional[Request] = None
):
    scope = _require_scope(db, current_user)
    try:
        feed = set_journal_saved(db, feed_id, int(scope.doctor.id), saved, scope=scope)
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Doctor education tables are not migrated yet")
    if not feed:
        raise HTTPException(status_code=404, detail="Feed not found or not belonging to doctor")
    return _served(feed, _reader_locale(db, current_user, request))


@router.post("/journal-feed/{feed_id}/save", response_model=DoctorJournalFeedResponse)
def save_journal_feed_item(
    feed_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("doctor")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Save a news item for the doctor (MyHub "Saved" tab). Idempotent."""
    return _save_journal_item(db, current_user, feed_id, True, request)


@router.delete("/journal-feed/{feed_id}/save", response_model=DoctorJournalFeedResponse)
def unsave_journal_feed_item(
    feed_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("doctor")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Remove a news item from the doctor's saved items. Idempotent."""
    return _save_journal_item(db, current_user, feed_id, False, request)


@router.get("/board-questions", response_model=List[DoctorBoardQuestionResponse])
def fetch_board_questions(
    limit: int = 5,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("doctor")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    scope = _require_scope(db, current_user)
    try:
        questions = get_doctor_board_questions(db, int(scope.doctor.id), limit, scope=scope)
        return [_normalize_board_question(question) for question in questions]
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Doctor education tables are not migrated yet")


@router.post("/board-questions/{question_id}/answer", response_model=SubmitAnswerResponse)
def answer_board_question(
    question_id: int,
    request: SubmitAnswerRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("doctor")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    scope = _require_scope(db, current_user)
    try:
        result = submit_board_question_answer(
            db, question_id, int(scope.doctor.id), request.selected_option, scope=scope
        )
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Doctor education tables are not migrated yet")
    if not result:
        raise HTTPException(status_code=404, detail="Question not found")
    resolved_correct_option = getattr(result, "correct_option", None) or getattr(
        result, "correct_answer", None
    )
    resolved_is_correct = getattr(result, "is_correct", None)
    if resolved_is_correct is None:
        resolved_is_correct = getattr(result, "answered_correctly", False)
    return SubmitAnswerResponse(
        is_correct=bool(resolved_is_correct),
        correct_option=str(resolved_correct_option),
        explanation=result.explanation_en,
        explanation_ru=getattr(result, "explanation_ru", None),
        explanation_uz=getattr(result, "explanation_uz", None),
    )


@router.get("/stats", response_model=DoctorStudyStatResponse)
def fetch_study_stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("doctor")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    doctor_id = _resolve_doctor_profile_id(db, current_user, clinic_id)
    try:
        stat = get_doctor_study_stats(db, doctor_id)
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Doctor education tables are not migrated yet")
    return stat
