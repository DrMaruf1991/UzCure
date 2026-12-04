"""
CaregiverObservation Model
===========================
Daily caregiver observation notes linked to a patient.
Visible to doctor and nurse by default; optionally visible to the patient.
Created: v0.8.0
"""

from sqlalchemy import Column, Integer, Text, Boolean, Date, DateTime, ForeignKey
from sqlalchemy.sql import func

from app.db.database import Base


class CaregiverObservation(Base):
    __tablename__ = "caregiver_observations"

    id = Column(Integer, primary_key=True, index=True)
    caregiver_link_id = Column(
        Integer,
        ForeignKey("caregiver_links.id"),
        nullable=False,
        index=True,
    )
    patient_id = Column(
        Integer,
        ForeignKey("patients.id"),
        nullable=False,
        index=True,
    )
    observation_date = Column(Date, nullable=False)
    observation_text = Column(Text, nullable=False)
    visible_to_doctor = Column(Boolean, default=True, nullable=False)
    visible_to_nurse = Column(Boolean, default=True, nullable=False)
    visible_to_patient = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    def __repr__(self) -> str:
        return (
            f"<CaregiverObservation(id={self.id}, "
            f"patient_id={self.patient_id}, "
            f"date={self.observation_date})>"
        )
