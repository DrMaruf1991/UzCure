from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from typing import List
from app.db.database import get_db
from app.api.deps import require_role, get_current_clinic_id
from app.models.user import User
from app.models.patient import Patient
from app.models.patient_learning_stat import PatientLearningStat
from app.schemas.education import (
    PatientEducationCardResponse,
    PatientLearningStatResponse,
    PatientEducationReactionRequest,
    PatientEducationReadSyncRequest,
    PatientEducationHistoryResponse,
    PatientEducationFeedbackRequest,
)
from app.services.education_news_service import (
    get_patient_education_cards_with_pipeline,
    get_patient_education_history,
    mark_card_read,
    mark_card_unread,
    update_card_reaction,
    get_patient_learning_stats,
)


router = APIRouter(prefix="/patient/learning")


def _get_patient_or_404(db: Session, user_id: int, clinic_id: int) -> Patient:
    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == user_id,
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail="Patient profile not found")
    return patient


@router.get("/cards", response_model=List[PatientEducationCardResponse])
def fetch_education_cards(
    limit: int = 10,
    slot: str = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("patient")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    try:
        patient = _get_patient_or_404(db, current_user.id, clinic_id)

        # Build minimal patient context for the safety pipeline
        stat = (
            db.query(PatientLearningStat)
            .filter(PatientLearningStat.patient_id == patient.id)
            .first()
        )
        patient_ctx = {
            "patient_id": patient.id,
            "last_pain_score": None,
            "last_mood": "ok",
            "learning_streak_days": stat.learning_streak_days if stat else 0,
            "total_articles_read": stat.total_articles_read if stat else 0,
            "diagnoses": [],
        }

        return get_patient_education_cards_with_pipeline(
            db,
            patient.id,
            patient_ctx=patient_ctx,
            slot=slot,
            limit=limit,
        )
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Patient learning tables are not migrated yet")


@router.post("/cards/{card_id}/read", response_model=PatientEducationCardResponse)
def read_education_card(
    card_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("patient")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    try:
        patient = _get_patient_or_404(db, current_user.id, clinic_id)
        card = mark_card_read(db, card_id, patient.id)
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Patient learning tables are not migrated yet")
    if not card:
        raise HTTPException(status_code=404, detail="Card not found")
    return card


@router.get("/history", response_model=PatientEducationHistoryResponse)
def get_learning_history(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("patient")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    try:
        patient = _get_patient_or_404(db, current_user.id, clinic_id)
        cards, total = get_patient_education_history(db, patient.id, limit=limit, offset=offset)
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Patient learning tables are not migrated yet")
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "cards": cards,
    }


@router.post("/cards/read-state/sync", response_model=dict)
def sync_card_read_state(
    payload: PatientEducationReadSyncRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("patient")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    try:
        patient = _get_patient_or_404(db, current_user.id, clinic_id)
        updated = 0
        skipped = 0
        for item in payload.items:
            card = (
                mark_card_read(db, item.card_id, patient.id)
                if item.is_read
                else mark_card_unread(db, item.card_id, patient.id)
            )
            if card:
                updated += 1
            else:
                skipped += 1
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Patient learning tables are not migrated yet")
    return {"status": "ok", "updated": updated, "skipped": skipped}


@router.put("/cards/{card_id}/reaction", response_model=PatientEducationCardResponse)
def set_card_reaction(
    card_id: int,
    payload: PatientEducationReactionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("patient")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    try:
        patient = _get_patient_or_404(db, current_user.id, clinic_id)
        card = update_card_reaction(db, card_id, patient.id, payload.reaction)
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Patient learning tables are not migrated yet")
    if not card:
        raise HTTPException(status_code=404, detail="Card not found")
    return card


@router.put("/cards/{card_id}/feedback", response_model=PatientEducationCardResponse)
def set_card_feedback(
    card_id: int,
    payload: PatientEducationFeedbackRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("patient")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Patient thumbs up/down + bookmark per spec §12A."""
    from app.models.patient_education_card import PatientEducationCard

    try:
        patient = _get_patient_or_404(db, current_user.id, clinic_id)
        card = (
            db.query(PatientEducationCard)
            .filter(
                PatientEducationCard.id == card_id,
                PatientEducationCard.patient_id == patient.id,
            )
            .first()
        )
        if not card:
            raise HTTPException(status_code=404, detail="Card not found")
        from app.services.patient_education_authority import card_is_authorized
        if not card_is_authorized(db, card):
            raise HTTPException(status_code=409, detail="patient_evidence_review_required")
        # Distinguish "field not sent" (skip) from "field set to null" (clear).
        # Pydantic v2: model_fields_set lists keys present in the request.
        fields_set = payload.model_fields_set
        if "was_helpful" in fields_set:
            card.was_helpful = payload.was_helpful
        if "was_bookmarked" in fields_set:
            card.was_bookmarked = bool(payload.was_bookmarked)
        db.commit()
        db.refresh(card)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=503, detail="Patient learning tables are not migrated yet")
    return card


@router.delete("/history/{card_id}", response_model=dict)
def remove_from_history(
    card_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("patient")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    try:
        patient = _get_patient_or_404(db, current_user.id, clinic_id)
        card = mark_card_unread(db, card_id, patient.id)
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Patient learning tables are not migrated yet")
    if not card:
        raise HTTPException(status_code=404, detail="Card not found")
    return {"status": "removed", "card_id": card_id}


@router.get("/stats", response_model=PatientLearningStatResponse)
def fetch_learning_stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("patient")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    try:
        patient = _get_patient_or_404(db, current_user.id, clinic_id)
        stat = get_patient_learning_stats(db, patient.id)
        if not stat:
            stat = PatientLearningStat(patient_id=patient.id)
            db.add(stat)
            db.commit()
            db.refresh(stat)
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Patient learning tables are not migrated yet")
    return stat
