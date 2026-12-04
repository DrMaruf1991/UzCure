from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, Boolean, JSON, func
from sqlalchemy.orm import relationship
from app.db.database import Base


class DoctorBoardQuestion(Base):
    __tablename__ = "doctor_board_questions"
    id = Column(Integer, primary_key=True, index=True)
    doctor_id = Column(
        Integer, ForeignKey("doctors.id", ondelete="CASCADE"), nullable=False, index=True
    )
    specialty = Column(String(100), nullable=True)
    theme = Column(String(50), default="board_prep")  # "board_prep" or "clinical_case"
    question_text_en = Column(Text, nullable=True)
    question_text_ru = Column(Text, nullable=True)
    question_text_uz = Column(Text, nullable=True)
    options = Column(JSON, nullable=False)  # e.g., {"A": "...", "B": "..."}
    correct_answer = Column(String(10), nullable=False)  # e.g., "B"
    explanation_en = Column(Text, nullable=True)
    explanation_ru = Column(Text, nullable=True)
    explanation_uz = Column(Text, nullable=True)
    topic = Column(String(100), nullable=True)
    difficulty = Column(String(50), default="medium")
    is_answered = Column(Boolean, default=False)
    answered_correctly = Column(Boolean, nullable=True)
    selected_option = Column(String(10), nullable=True)
    answered_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    doctor = relationship("Doctor", backref="board_questions")

    # ── v4: Question generation metadata ──
    generation_reason = Column(
        String(50), nullable=True
    )  # weak_topic | core | adjacent | wildcard | review
    slot_label = Column(String(30), nullable=True)  # morning_session | evening_session
    question_hash = Column(String(32), nullable=True)  # dedup hash for spaced repetition
    reference = Column(Text, nullable=True)  # REAL, NAMED source (mandatory per spec)
    high_yield_pearl = Column(Text, nullable=True)  # one memorable teaching point (EN)
    high_yield_pearl_ru = Column(Text, nullable=True)
    high_yield_pearl_uz = Column(Text, nullable=True)
    domain = Column(String(100), nullable=True)  # e.g., stroke_rehabilitation
    topic_tags = Column(JSON, nullable=True)  # ["specific", "topics"]
