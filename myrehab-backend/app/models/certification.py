"""
Certification Tracking Model
============================
Track professional certifications for doctors and therapists.
Created: v0.8.0
"""

from datetime import date
from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    Date,
    ForeignKey,
    Boolean,
    Text,
    CheckConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.db.database import Base


class Certification(Base):
    """Professional certification for a healthcare provider."""

    __tablename__ = "certifications"
    __table_args__ = (
        # INVARIANT: a verified certification carries its verification time. The
        # verify endpoint sets is_verified + verified_at together; this stops a
        # "verified" but untimestamped (unauditable) record from ever existing.
        CheckConstraint(
            "NOT is_verified OR verified_at IS NOT NULL",
            name="ck_certification_verified_has_timestamp",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    certification_name = Column(String(200), nullable=False)
    certification_code = Column(String(50), nullable=True)
    issuing_body = Column(String(200), nullable=False)

    category = Column(String(100), nullable=True)
    specialty = Column(String(100), nullable=True)

    issue_date = Column(Date, nullable=False)
    expiry_date = Column(Date, nullable=True)

    status = Column(String(30), default="active")

    certificate_number = Column(String(100), nullable=True)
    verification_url = Column(String(500), nullable=True)
    is_verified = Column(Boolean, default=False)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    verified_by = Column(Integer, ForeignKey("users.id"), nullable=True)

    document_url = Column(String(500), nullable=True)
    notes = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user = relationship("User", foreign_keys=[user_id], backref="certifications")

    @property
    def is_expired(self) -> bool:
        if not self.expiry_date:
            return False
        return self.expiry_date < date.today()

    @property
    def days_until_expiry(self) -> int:
        if not self.expiry_date:
            return 999
        return (self.expiry_date - date.today()).days

    def check_and_update_status(self):
        if self.is_expired:
            self.status = "expired"
        elif self.days_until_expiry <= 30:
            self.status = "pending_renewal"


class CertificationRequirement(Base):
    """Required certifications for specific roles."""

    __tablename__ = "certification_requirements"

    id = Column(Integer, primary_key=True, index=True)
    role = Column(String(50), nullable=False)
    specialty = Column(String(100), nullable=True)
    certification_name = Column(String(200), nullable=False)
    issuing_body = Column(String(200), nullable=True)
    is_mandatory = Column(Boolean, default=True)
    description = Column(Text, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


COMMON_CERTIFICATIONS = [
    {"name": "Medical License", "category": "General", "issuing_body": "Ministry of Health"},
    {"name": "BLS - Basic Life Support", "category": "Emergency", "issuing_body": "AHA"},
    {
        "name": "ACLS - Advanced Cardiac Life Support",
        "category": "Emergency",
        "issuing_body": "AHA",
    },
    {
        "name": "Board Certification - Physical Medicine",
        "category": "Physical Therapy",
        "issuing_body": "Medical Board",
    },
    {
        "name": "Board Certification - Cardiology",
        "category": "Cardiology",
        "issuing_body": "Medical Board",
    },
    {
        "name": "Board Certification - Neurology",
        "category": "Neurology",
        "issuing_body": "Medical Board",
    },
    {
        "name": "Certified Stroke Rehabilitation Specialist",
        "category": "Stroke",
        "issuing_body": "ACRM",
    },
    {
        "name": "Certified Cardiac Rehabilitation Professional",
        "category": "Cardiology",
        "issuing_body": "AACVPR",
    },
    {"name": "Orthopedic Clinical Specialist", "category": "Orthopedics", "issuing_body": "ABPTS"},
    {"name": "Neurologic Clinical Specialist", "category": "Neurology", "issuing_body": "ABPTS"},
    {"name": "Geriatric Clinical Specialist", "category": "Geriatrics", "issuing_body": "ABPTS"},
]


# Backwards-compatible alias
DoctorCertification = Certification
