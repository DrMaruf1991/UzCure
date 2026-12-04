from sqlalchemy import Column, Integer, DateTime, ForeignKey, JSON, func
from sqlalchemy.orm import relationship
from app.db.database import Base


class PatientLearningStat(Base):
    __tablename__ = "patient_learning_stats"
    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(
        Integer,
        ForeignKey("patients.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    learning_streak_days = Column(Integer, default=0)
    articles_read_this_month = Column(Integer, default=0)
    total_articles_read = Column(Integer, default=0)
    interested_topics = Column(JSON, nullable=True)
    last_read_date = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    patient = relationship("Patient", backref="learning_stats", uselist=False)
