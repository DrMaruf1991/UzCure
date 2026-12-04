from sqlalchemy import Column, Integer, String, Boolean, DateTime, JSON, ForeignKey, func
from app.db.database import Base


class DoctorClinicalCase(Base):
    __tablename__ = "doctor_clinical_cases"
    id = Column(Integer, primary_key=True, index=True)
    case_type = Column(
        String(30), nullable=False, index=True
    )  # "case_of_week" | "diagnostic_puzzle" | "dilemma"
    title = Column(String(200), nullable=False)  # English (source of truth)
    # Translations (v1054). Nullable: a case generated before the migration, or
    # one whose translation call failed, falls back to the English column rather
    # than rendering a blank card. Wider than `title` because Cyrillic and Uzbek
    # renderings of a clinical title run longer than the English.
    title_uz = Column(String(300), nullable=True)
    title_ru = Column(String(300), nullable=True)
    specialty = Column(String(100), nullable=True, index=True)
    difficulty = Column(String(20), nullable=True)  # "beginner" | "intermediate" | "advanced"
    content = Column(JSON, nullable=False)  # full case content per spec
    content_uz = Column(JSON, nullable=True)
    content_ru = Column(JSON, nullable=True)
    week_label = Column(String(20), nullable=True)  # e.g. "2026-W17" for case_of_week rotation
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class DoctorClinicalCaseCompletion(Base):
    __tablename__ = "doctor_clinical_case_completions"
    id = Column(Integer, primary_key=True, index=True)
    doctor_id = Column(
        Integer, ForeignKey("doctors.id", ondelete="CASCADE"), nullable=False, index=True
    )
    case_id = Column(
        Integer, ForeignKey("doctor_clinical_cases.id", ondelete="CASCADE"), nullable=False
    )
    selected_answer = Column(String(10), nullable=True)  # for puzzles/dilemmas
    is_correct = Column(Boolean, nullable=True)
    completed_at = Column(DateTime(timezone=True), server_default=func.now())
