"""
Patient Lab Results — v6.2
Structured lab values with units + reference ranges for safety decisions.
Required for: renal dose adjustment, drug safety, nutrition planning.
Evidence: KDIGO CKD 2024, ADA Diabetes Standards 2024, ESC HF Guidelines 2023.
"""

from sqlalchemy import Column, Integer, String, DateTime, Numeric, Boolean, ForeignKey
from sqlalchemy.sql import func
from app.core.encryption import EncryptedText
from app.db.database import Base


class PatientLabResult(Base):
    __tablename__ = "patient_lab_results"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # Test identification
    test_name = Column(
        String(100), nullable=False, index=True
    )  # creatinine, egfr, hba1c, potassium, etc.
    test_category = Column(
        String(50), nullable=True
    )  # renal, metabolic, hematologic, hepatic, cardiac
    loinc_code = Column(String(20), nullable=True)  # LOINC standard code

    # Value + units
    value = Column(Numeric(10, 3), nullable=False)
    unit = Column(String(30), nullable=False)  # mg/dL, mL/min/1.73m2, %, mmol/L, etc.

    # Reference range
    reference_min = Column(Numeric(10, 3), nullable=True)
    reference_max = Column(Numeric(10, 3), nullable=True)
    is_abnormal = Column(Boolean, default=False)
    abnormal_direction = Column(String(10), nullable=True)  # HIGH, LOW, CRITICAL_HIGH, CRITICAL_LOW

    # Currency
    collected_at = Column(DateTime(timezone=True), nullable=True)  # when specimen was taken
    is_current = Column(Boolean, default=True)  # most recent for this test
    superseded_by = Column(Integer, nullable=True)  # id of newer result

    # Provenance
    reported_by = Column(String(100), nullable=True)  # lab name or doctor
    notes = Column(EncryptedText, nullable=True)

    # Review and release (v1113). A result used to be patient-visible the
    # instant it was inserted. `released_at IS NULL` now means "held for
    # clinician review"; every pre-v1113 row was backfilled to its creation
    # time so the gate hides nothing that was already readable.
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    reviewed_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    released_at = Column(DateTime(timezone=True), nullable=True, index=True)
    release_note = Column(String(500), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
