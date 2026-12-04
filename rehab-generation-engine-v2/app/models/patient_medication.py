"""
PatientMedication Model
=======================
Per-patient drug rows. Drug-property metadata (rehab risk, monitoring, affects_*
booleans) lives in the universal `medication_rules` store — never on the
per-patient row. See migration v950_strip_patient_drug_props.
"""

from sqlalchemy import Column, Integer, String, ForeignKey, Date, DateTime, Boolean, JSON, Text, event
from sqlalchemy.sql import func

from app.core.encryption import EncryptedJSON, EncryptedString, EncryptedText
from app.db.database import Base


class PatientMedication(Base):
    __tablename__ = "patient_medications"

    id = Column(Integer, primary_key=True, index=True)

    patient_id = Column(
        Integer,
        ForeignKey("patients.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    clinic_id = Column(
        Integer,
        ForeignKey("clinics.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    drug_name = Column(EncryptedText, nullable=False)
    # Legacy column kept NOT NULL in DB; mirrors drug_name on insert.
    medication_name = Column(EncryptedText, nullable=False)
    drug_generic_name = Column(EncryptedString(512), nullable=True)
    drug_class = Column(String(100), nullable=True)

    dose = Column(Text, nullable=True)
    frequency = Column(Text, nullable=True)
    route = Column(String(50), nullable=True)

    # Per-day dose slots in HH:MM format (local clinic time, GMT+5).
    # Doctor edits via /doctor/plans/.../medications/{id}.
    # JSON works on Postgres (native) and SQLite tests (stored as text).
    dose_times = Column(JSON, nullable=True)
    notes = Column(EncryptedText, nullable=True)
    # Immutable original timing expressions plus an append-only record of
    # explicit clinician scheduling decisions. Never inferred from edited notes.
    schedule_source_json = Column(EncryptedJSON, nullable=True)

    intended_indication = Column(EncryptedText, nullable=True)
    indication_status = Column(String(50), default="unverified")

    supporting_guidelines = Column(EncryptedText, nullable=True)
    evidence_strength = Column(String(50), nullable=True)

    is_active = Column(Boolean, default=True)
    # Calendar days on the clinic's calendar, inclusive. DATE, as the schema
    # has always stored them (alembic v101_missing_tables.py:183-184; staging
    # catalog `date`). Declaring DateTime(timezone=True) here made the ORM-built
    # test schema store timestamps while the real one returned `datetime.date`,
    # and every reconcile crashed on `.tzinfo` (register DD-1).
    start_date = Column(Date, nullable=True)
    end_date = Column(Date, nullable=True)

    # Reconciliation provenance (v1026). An AI-generated plan proposes a
    # medication_schedule; those rows land source='ai_plan',
    # reconciliation_status='pending', is_active=False and MUST be reconciled by
    # a doctor before they go active: is_active drives reminders, and the next
    # generation's Patient360 snapshot leaves out unreconciled ai_plan rows
    # (patient_context_snapshot.assemble_patient360_snapshot).
    # Doctor-entered / baseline rows default to 'doctor' + 'reconciled' (trusted).
    source = Column(String(20), nullable=False, default="doctor")
    reconciliation_status = Column(String(20), nullable=False, default="reconciled")

    entered_by = Column(Integer, ForeignKey("users.id"), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<PatientMedication(id={self.id}, patient_id={self.patient_id})>"


@event.listens_for(PatientMedication, "before_insert")
@event.listens_for(PatientMedication, "before_update")
def _mirror_drug_to_medication_name(_mapper, _connection, target: "PatientMedication") -> None:
    # Legacy medication_name column is NOT NULL; auto-sync from drug_name.
    if not target.medication_name and target.drug_name:
        target.medication_name = target.drug_name
