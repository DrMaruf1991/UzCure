"""Doctor review/rating history.

Stores anonymized, clinic-aware review history to back global doctor portfolio
metrics already present on `doctors`.
"""

from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, Boolean, CheckConstraint
from sqlalchemy.sql import func

from app.db.database import Base


class DoctorReview(Base):
    __tablename__ = "doctor_reviews"
    __table_args__ = (
        CheckConstraint("rating >= 1 AND rating <= 5", name="ck_doctor_reviews_rating_1_5"),
    )

    id = Column(Integer, primary_key=True, index=True)
    doctor_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="SET NULL"), nullable=True, index=True
    )
    rating = Column(Integer, nullable=False)
    review_text = Column(Text, nullable=True)
    feedback_summary = Column(String(300), nullable=True)
    is_anonymized = Column(Boolean, default=True, nullable=False)
    is_public = Column(Boolean, default=True, nullable=False)
    source = Column(String(30), default="in_app", nullable=False)  # in_app, imported, survey
    reviewed_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
