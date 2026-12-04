"""
Certification Tracking API Endpoints
====================================
Professional certification management for healthcare providers.
"""

from datetime import datetime, date, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session
from sqlalchemy import and_

from app.db.database import get_db
from app.api.deps import get_current_user, require_role
from app.models.user import User
from app.models.certification import Certification, COMMON_CERTIFICATIONS
from app.core.messages import get_message, MessageKey

from app.schemas.responses import (
    CertCommonResponse,
    CertActionResponse,
)

router = APIRouter()


# ============ SCHEMAS ============


class CertificationCreate(BaseModel):
    certification_name: str
    issuing_body: str
    category: Optional[str] = None
    specialty: Optional[str] = None
    issue_date: date
    expiry_date: Optional[date] = None
    certificate_number: Optional[str] = None
    verification_url: Optional[str] = None
    document_url: Optional[str] = None
    notes: Optional[str] = None


class CertificationUpdate(BaseModel):
    expiry_date: Optional[date] = None
    certificate_number: Optional[str] = None
    verification_url: Optional[str] = None
    document_url: Optional[str] = None
    notes: Optional[str] = None
    status: Optional[str] = None


class CertificationResponse(BaseModel):
    id: int
    user_id: int
    certification_name: str
    certification_code: Optional[str]
    issuing_body: str
    category: Optional[str]
    specialty: Optional[str]
    issue_date: date
    expiry_date: Optional[date]
    status: str
    certificate_number: Optional[str]
    is_verified: bool
    days_until_expiry: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CertificationSummary(BaseModel):
    total: int
    active: int
    expiring_soon: int
    expired: int
    pending_verification: int


# ============ ENDPOINTS ============


@router.get("/common", response_model=CertCommonResponse)
def get_common_certifications() -> dict:
    """Get list of common certifications."""
    # CertCommonResponse is an envelope {certifications: [...]}; return the
    # documented shape rather than a bare list (which failed response validation).
    return {"certifications": COMMON_CERTIFICATIONS}


@router.get("/my", response_model=List[CertificationResponse])
def get_my_certifications(
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """Get all certifications for current user."""
    certs = (
        db.query(Certification)
        .filter(Certification.user_id == current_user.id)
        .order_by(Certification.expiry_date.asc().nullslast())
        .all()
    )

    # Update status for each
    for cert in certs:
        cert.check_and_update_status()
    db.commit()

    return certs


@router.get("/my/summary", response_model=CertificationSummary)
def get_my_certification_summary(
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """Get certification summary for current user."""
    certs = db.query(Certification).filter(Certification.user_id == current_user.id).all()

    return CertificationSummary(
        total=len(certs),
        active=len([c for c in certs if c.status == "active"]),
        expiring_soon=len([c for c in certs if c.expiry_date and 0 < c.days_until_expiry <= 30]),
        expired=len([c for c in certs if c.status == "expired"]),
        pending_verification=len([c for c in certs if not c.is_verified]),
    )


@router.post("/", response_model=CertificationResponse)
def add_certification(
    data: CertificationCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Add a new certification."""
    cert = Certification(
        user_id=current_user.id,
        certification_name=data.certification_name,
        issuing_body=data.issuing_body,
        category=data.category,
        specialty=data.specialty,
        issue_date=data.issue_date,
        expiry_date=data.expiry_date,
        certificate_number=data.certificate_number,
        verification_url=data.verification_url,
        document_url=data.document_url,
        notes=data.notes,
        status="active" if not data.expiry_date or data.expiry_date >= date.today() else "expired",
    )

    db.add(cert)
    db.commit()
    db.refresh(cert)

    return cert


@router.put("/{cert_id}", response_model=CertificationResponse)
def update_certification(
    cert_id: int,
    data: CertificationUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Update a certification."""
    cert = (
        db.query(Certification)
        .filter(Certification.id == cert_id, Certification.user_id == current_user.id)
        .first()
    )

    if not cert:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.CERTIFICATION_NOT_FOUND))

    if data.expiry_date:
        cert.expiry_date = data.expiry_date
    if data.certificate_number:
        cert.certificate_number = data.certificate_number
    if data.verification_url:
        cert.verification_url = data.verification_url
    if data.document_url:
        cert.document_url = data.document_url
    if data.notes:
        cert.notes = data.notes
    if data.status:
        cert.status = data.status

    cert.check_and_update_status()
    db.commit()
    db.refresh(cert)

    return cert


@router.delete("/{cert_id}", response_model=CertActionResponse)
def delete_certification(
    cert_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """Delete a certification."""
    cert = (
        db.query(Certification)
        .filter(Certification.id == cert_id, Certification.user_id == current_user.id)
        .first()
    )

    if not cert:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.CERTIFICATION_NOT_FOUND))

    db.delete(cert)
    db.commit()

    return {"message": "Certification deleted"}


@router.post("/{cert_id}/verify", response_model=CertActionResponse)
def verify_certification(
    cert_id: int,
    current_user: User = Depends(require_role("admin")),  # P1-17 FIX: was get_current_user
    db: Session = Depends(get_db),
):
    """Verify a certification (admin only)."""

    cert = db.query(Certification).filter(Certification.id == cert_id).first()

    if not cert:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.CERTIFICATION_NOT_FOUND))

    cert.is_verified = True
    cert.verified_at = datetime.now(timezone.utc)
    cert.verified_by = current_user.id

    db.commit()

    return {"message": "Certification verified", "verified_at": cert.verified_at}


@router.get("/expiring", response_model=List[CertificationResponse])
def get_expiring_certifications(
    days: int = 30, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """Get certifications expiring within specified days."""

    from datetime import timedelta

    cutoff_date = date.today() + timedelta(days=days)

    certs = (
        db.query(Certification)
        .filter(
            and_(
                Certification.user_id == current_user.id,
                Certification.expiry_date != None,
                Certification.expiry_date <= cutoff_date,
                Certification.status != "expired",
            )
        )
        .all()
    )

    return certs
