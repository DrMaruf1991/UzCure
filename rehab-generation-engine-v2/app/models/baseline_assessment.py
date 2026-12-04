"""BaselineAssessment Model - Required before plan generation."""

from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, Boolean, JSON

from app.core.encryption import EncryptedJSON, EncryptedString, EncryptedText
from sqlalchemy.orm import relationship
from app.db.database import Base


class BaselineAssessment(Base):
    __tablename__ = "baseline_assessments"
    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), unique=True, nullable=False)
    primary_diagnosis = Column(EncryptedString(512), nullable=False)
    diagnosis_icd10 = Column(EncryptedString(512), nullable=True)
    diagnosis_date = Column(DateTime, nullable=True)
    diagnosis_details = Column(EncryptedText, nullable=True)
    secondary_diagnoses = Column(EncryptedJSON, nullable=True)
    functional_level = Column(String(50), nullable=False)
    mobility_status = Column(String(100), nullable=True)
    baseline_pain = Column(Integer, nullable=True)
    baseline_function = Column(Integer, nullable=True)
    red_flags = Column(JSON, nullable=True)
    red_flags_notes = Column(EncryptedText, nullable=True)  # PHI: encrypted at rest
    absolute_contraindications = Column(Text, nullable=True)
    relative_contraindications = Column(Text, nullable=True)
    comorbidities = Column(JSON, nullable=True)
    comorbidities_details = Column(Text, nullable=True)
    medications = Column(JSON, nullable=True)
    safety_thresholds = Column(JSON, nullable=True)
    patient_goals = Column(Text, nullable=True)
    clinical_goals = Column(Text, nullable=True)
    expected_duration_weeks = Column(Integer, nullable=True)
    expected_duration_months = Column(Integer, nullable=True)
    is_complete = Column(Boolean, default=False)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
    modified_rankin_scale = Column(Integer, nullable=True)
    modified_ashworth_scale = Column(JSON, nullable=True)
    barthel_index = Column(Integer, nullable=True)
    borg_dyspnea_baseline = Column(Integer, nullable=True)
    sitting_balance_seconds = Column(Integer, nullable=True)
    standing_balance_seconds = Column(Integer, nullable=True)
    transfer_level = Column(String(50), nullable=True)
    walking_distance_meters = Column(Integer, nullable=True)
    walking_aid = Column(String(50), nullable=True)
    bladder_status = Column(String(50), nullable=True)
    stroke_specific = Column(JSON, nullable=True)
    cardiac_specific = Column(JSON, nullable=True)

    patient = relationship("Patient", back_populates="baseline_assessment")

    def is_ready_for_plan(self):
        missing = []
        if not self.primary_diagnosis:
            missing.append("primary_diagnosis")
        if not self.functional_level:
            missing.append("functional_level")
        if self.red_flags is None:
            missing.append("red_flags")
        if self.safety_thresholds is None:
            missing.append("safety_thresholds")
        return len(missing) == 0, missing

    def has_red_flags(self):
        return any(self.red_flags.values()) if self.red_flags else False

    def mark_complete(self):
        self.is_complete = True
        self.completed_at = datetime.now(timezone.utc)
