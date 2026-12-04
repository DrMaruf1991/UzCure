"""A doctor's statement about one Patient 360 field: value or state, reason, author, version.

Directive 2026-10-18 §4 (View → Add → Edit → Save → Audit History; distinct Not Documented /
Not Assessed / Pending Verification / Not Applicable / Unavailable). Until this table nothing
held a doctor-entered chart fact with attribution: ``baseline_assessments`` is one unattributed
row per patient, ``patients`` is updated in place without audit (Fable/Astra baseline
2026-10-18). Rows are append-only versions: a new statement supersedes the current one
(``supersedes_id``, ``version``), nothing is updated in place, and the chain is the history.

The value is free clinical content the clinician typed or relayed (PHI, encrypted at rest).
No value here is generated, defaulted or inferred by the system.
"""
from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.sql import func

from app.core.encryption import EncryptedJSON, EncryptedText
from app.db.database import Base


class PatientClinicalEntry(Base):
    __tablename__ = "patient_clinical_entries"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False, index=True)
    # A code of app.schemas.chart_vocabulary (CLINICAL_FIELDS | REHABILITATION_FIELDS).
    field = Column(String(64), nullable=False, index=True)
    # One of chart_vocabulary.DOCTOR_STATED_STATES.
    state = Column(String(32), nullable=False)
    # The recorded value for a value state ({"text": ...} or a structured record); null otherwise.
    value = Column(EncryptedJSON, nullable=True)
    # Why the state was stated (required for not_applicable).
    reason = Column(EncryptedText, nullable=True)
    # "clinician" | "patient_reported" (chart_vocabulary.ENTRY_SOURCES).
    source = Column(String(20), nullable=False, default="clinician")
    recorded_by = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    recorded_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    version = Column(Integer, nullable=False, default=1)
    supersedes_id = Column(Integer, ForeignKey("patient_clinical_entries.id"), nullable=True)
    is_current = Column(Boolean, nullable=False, default=True, index=True)

    __table_args__ = (
        UniqueConstraint("patient_id", "field", "version", name="uq_patient_clinical_entry_version"),
        Index("ix_patient_clinical_entries_current", "patient_id", "field", "is_current"),
    )
