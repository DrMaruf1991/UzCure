from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Float, func
from sqlalchemy.orm import relationship
from app.db.database import Base


class DoctorStudyStat(Base):
    __tablename__ = "doctor_study_stats"
    id = Column(Integer, primary_key=True, index=True)
    doctor_id = Column(
        Integer,
        ForeignKey("doctors.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    streak_days = Column(Integer, default=0)
    total_answered = Column(Integer, default=0)
    correct_answers = Column(Integer, default=0)
    accuracy_percent = Column(Float, default=0.0)
    weakest_topic = Column(String(100), nullable=True)
    best_topic = Column(String(100), nullable=True)
    last_study_date = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    doctor = relationship("Doctor", backref="study_stats", uselist=False)
