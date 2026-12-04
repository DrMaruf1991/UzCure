"""Patient model — clinic-scoped patient enrollment.

Semantics:
- A patient row represents this person inside one clinic.
- The same global user may have multiple patient rows across clinics.
- Identity PHI (full_name, phone) lives on the linked User row.
- Clinical context (diagnosis) is encrypted at rest on this row.
"""

from sqlalchemy import Column, Integer, String, ForeignKey, Boolean, DateTime, CheckConstraint, Index, text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.db.database import Base
from app.models.user import User
from app.core.encryption import EncryptedString, EncryptedDate


class Patient(Base):
    __tablename__ = "patients"
    __table_args__ = (
        # INVARIANT, enforced by the DB on every write: an 'active' enrollment
        # has not been discharged (discharged_at IS NULL). The code sets the two
        # together (discharge sets both; re-enrol clears discharged_at), so this
        # holds by construction — the constraint stops a stale/legacy row, or a
        # future path that flips status without clearing the timestamp, from
        # leaving an 'active' patient that every enrollment_status='active' query
        # would still treat as enrolled.
        CheckConstraint(
            "enrollment_status <> 'active' OR discharged_at IS NULL",
            name="ck_patients_active_not_discharged",
        ),
        # IDENTITY, enforced by the DB (v1211): one enrollment per account per
        # clinic. Every creator looks the pair up and inserts when absent; two
        # concurrent creators used to leave two rows and split the chart. A row
        # without an account (user_id NULL) is a chart, not a collision.
        Index(
            "uq_patients_user_clinic",
            "user_id",
            "clinic_id",
            unique=True,
            postgresql_where=text("user_id IS NOT NULL"),
            sqlite_where=text("user_id IS NOT NULL"),
        ),
        {"extend_existing": True},
    )

    id = Column(Integer, primary_key=True, index=True)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    enrollment_status = Column(String(20), default="active", nullable=False, index=True)
    enrolled_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    discharged_at = Column(DateTime(timezone=True), nullable=True)
    external_patient_code = Column(String(100), nullable=True)

    diagnosis = Column(EncryptedString(1024), nullable=True)
    # Separate from encrypted clinical prose; trusted erasure fences permission use.
    source_permission_erased_at = Column(DateTime(timezone=True), nullable=True)

    # ===== STUDY CONTEXT (NEW - Audit Recommendation) =====
    # For clinical trials and pilot programs
    is_pilot = Column(Boolean, default=False)
    pilot_id = Column(String(100), nullable=True)
    # Example: "MOH_Rural_TKA_2026"

    cohort = Column(String(50), nullable=True)
    # Example: "intervention_group_A", "control_group"

    data_collection_strictness = Column(String(20), default="standard")
    # "standard", "high" (enforces mandatory completion of PROMs)

    study_consent_at = Column(DateTime(timezone=True), nullable=True)
    study_withdrawn_at = Column(DateTime(timezone=True), nullable=True)

    # ===== EQUITY METRICS (NEW - Audit Recommendation) =====
    # For MOH equity reporting (Rural vs Urban, etc.)
    region_type = Column(String(20), nullable=True)
    # "rural", "urban", "semi_urban"

    region_code = Column(String(50), nullable=True)
    # Example: "tashkent_01", "samarkand_rural_03"

    connectivity_type = Column(String(20), nullable=True)
    # "online", "offline", "intermittent"

    literacy_level = Column(String(20), nullable=True)
    # "high", "medium", "low"

    primary_language = Column(String(10), default="uz")
    # "uz", "ru", "en"

    # ===== CAREGIVER (PHI lives on caregiver_links) =====
    has_caregiver = Column(Boolean, default=False)
    caregiver_relationship = Column(String(50), nullable=True)  # Not PHI - relationship type

    # ===== DEMOGRAPHICS (Phase 2) =====
    date_of_birth = Column(EncryptedDate, nullable=True)  # PHI: encrypted at rest (ISO date)
    gender_identity = Column(String(20), nullable=True)

    # ===== TIMESTAMPS =====
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    @property
    def display_name(self) -> str | None:
        return self.user.full_name if self.user else None

    # Existing relationships
    user = relationship(User, foreign_keys=[user_id], uselist=False)
    daily_logs = relationship(
        "DailyLog", back_populates="patient", order_by="desc(DailyLog.log_date)"
    )
    baseline_assessment = relationship(
        "BaselineAssessment", back_populates="patient", uselist=False
    )
    doctor_actions = relationship(
        "DoctorAction", back_populates="patient", order_by="desc(DoctorAction.created_at)"
    )

    enrollment_events = relationship(
        "PatientEnrollmentEvent",
        primaryjoin="Patient.id==PatientEnrollmentEvent.patient_id",
        order_by="desc(PatientEnrollmentEvent.happened_at)",
        lazy="selectin",
    )


# Transitional naming alias:
# business semantics treat this row as clinic-specific patient enrollment.
PatientEnrollment = Patient
