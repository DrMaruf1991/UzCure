"""Treating clinician review; existing records remain inspectable, never auto-approved."""

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.db.database import get_db
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient_education_card import PatientEducationCard
from app.models.patient_education_review import PatientEducationReview
from app.services import patient_education_authority as authority

router = APIRouter(prefix="/patients/{patient_id}/cards")


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: int
    expected_content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_plan_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence_ids: list[str] = Field(min_length=1, max_length=100)
    valid_until: datetime
    reviewed_content_and_evidence: Literal[True]


def _scope(db, patient_id, clinic_id, user):
    assignment = (
        db.query(DoctorPatient.id)
        .filter(
            active_assignment_filter(doctor_id=user.id, patient_id=patient_id, clinic_id=clinic_id)
        )
        .first()
    )
    if not assignment:
        raise HTTPException(404, "Patient not assigned to this clinician")


def _card(db, patient_id, card_id):
    card = (
        db.query(PatientEducationCard)
        .filter(PatientEducationCard.id == card_id, PatientEducationCard.patient_id == patient_id)
        .with_for_update()
        .first()
    )
    if not card:
        raise HTTPException(404, "Card not found")
    return card


@router.get("")
def list_for_review(
    patient_id: int,
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    _scope(db, patient_id, clinic_id, user)
    cards = (
        db.query(PatientEducationCard)
        .filter(PatientEducationCard.patient_id == patient_id)
        .order_by(PatientEducationCard.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    latest = {}
    if cards:
        reviews = (
            db.query(PatientEducationReview)
            .filter(
                PatientEducationReview.card_id.in_([card.id for card in cards]),
                PatientEducationReview.patient_id == patient_id,
                PatientEducationReview.clinic_id == clinic_id,
            )
            .order_by(PatientEducationReview.id.desc())
            .all()
        )
        for review in reviews:
            latest.setdefault(
                review.card_id,
                {
                    "review_id": review.id,
                    "reviewed_at": review.reviewed_at,
                    "valid_until": review.valid_until,
                    "revoked_at": review.revoked_at,
                    "reviewer_user_id": review.reviewer_user_id,
                },
            )
    return {
        "cards": [
            {
                "id": card.id,
                "content_hash": authority.card_content_hash(card),
                "delivery_authorized": authority.card_is_authorized(db, card),
                "latest_review": latest.get(card.id),
                "content": {key: getattr(card, key, None) for key in authority.CONTENT_FIELDS},
            }
            for card in cards
        ],
        "offset": offset,
        "limit": limit,
    }


@router.get("/{card_id}/review-context")
def get_context(
    patient_id: int,
    card_id: int,
    plan_id: int,
    db: Session = Depends(get_db),
    user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    _scope(db, patient_id, clinic_id, user)
    card = _card(db, patient_id, card_id)
    try:
        return authority.review_context(db, card=card, plan_id=plan_id, clinic_id=clinic_id)
    except authority.EducationReviewRefused as exc:
        raise HTTPException(409, exc.code) from None


@router.post("/{card_id}/reviews", status_code=201)
def create_review(
    patient_id: int,
    card_id: int,
    payload: ReviewRequest,
    db: Session = Depends(get_db),
    user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    _scope(db, patient_id, clinic_id, user)
    card = _card(db, patient_id, card_id)
    try:
        review = authority.record_review(
            db,
            card=card,
            clinic_id=clinic_id,
            reviewer_user_id=user.id,
            **payload.model_dump(exclude={"reviewed_content_and_evidence"}),
        )
        db.commit()
        return {
            "review_id": review.id,
            "content_hash": review.content_hash,
            "plan_revision": review.plan_revision,
            "valid_until": review.valid_until,
        }
    except authority.EducationReviewRefused as exc:
        db.rollback()
        raise HTTPException(409, exc.code) from None


@router.post("/{card_id}/reviews/{review_id}/revoke")
def revoke_review(
    patient_id: int,
    card_id: int,
    review_id: int,
    db: Session = Depends(get_db),
    user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    _scope(db, patient_id, clinic_id, user)
    _card(db, patient_id, card_id)
    review = (
        db.query(PatientEducationReview)
        .filter(
            PatientEducationReview.id == review_id,
            PatientEducationReview.card_id == card_id,
            PatientEducationReview.patient_id == patient_id,
            PatientEducationReview.clinic_id == clinic_id,
        )
        .with_for_update()
        .first()
    )
    if not review:
        raise HTTPException(404, "Review not found")
    if review.revoked_at is None:
        review.revoked_at = datetime.now(timezone.utc)
        review.revoked_by_user_id = user.id
        db.commit()
    return {"review_id": review.id, "revoked": True}
