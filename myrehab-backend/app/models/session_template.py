"""
Session Templates — v6.1 Table 18
Defines warmup/main/cooldown/education structure per specialty+phase.
total_minutes is computed in application logic (not GENERATED ALWAYS — SQLAlchemy limitation).
"""

from sqlalchemy import Column, Integer, String, Text, Boolean
from app.db.database import Base


class SessionTemplate(Base):
    __tablename__ = "session_templates"

    id = Column(Integer, primary_key=True, index=True)
    specialty = Column(String(50), nullable=False, index=True)
    phase = Column(String(30), nullable=False)
    warmup_minutes = Column(Integer, nullable=False, default=5)
    main_minutes = Column(Integer, nullable=False, default=20)
    cooldown_minutes = Column(Integer, nullable=False, default=5)
    education_minutes = Column(Integer, nullable=False, default=5)
    max_exercises_in_main = Column(Integer, default=6)
    rest_between_exercises_sec = Column(Integer, default=60)
    sessions_per_week_min = Column(Integer, default=3)
    sessions_per_week_max = Column(Integer, default=5)
    preferred_time_of_day = Column(String(20), nullable=True)
    notes = Column(Text, nullable=True)
    version = Column(Integer, default=1)
    is_active = Column(Boolean, default=True)

    @property
    def total_minutes(self):
        return (
            self.warmup_minutes + self.main_minutes + self.cooldown_minutes + self.education_minutes
        )
