from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, Boolean, func
from sqlalchemy.orm import relationship
from app.db.database import Base


class PatientEducationCard(Base):
    __tablename__ = "patient_education_cards"
    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    applicable_condition = Column(String(100), nullable=True)
    applicable_medication = Column(String(100), nullable=True)
    theme_type = Column(
        String(50), nullable=False
    )  # e.g., "condition_explainer", "medication_guide", "warning_sign"
    title_en = Column(String(200), nullable=True)
    title_ru = Column(String(200), nullable=True)
    title_uz = Column(String(200), nullable=True)
    content_en = Column(Text, nullable=True)
    content_ru = Column(Text, nullable=True)
    content_uz = Column(Text, nullable=True)
    reading_level = Column(String(50), nullable=True)
    is_read = Column(Boolean, default=False)
    read_at = Column(DateTime(timezone=True), nullable=True)
    reaction = Column(String(20), nullable=True)  # "like", "dislike", "confused"
    delivered_at = Column(DateTime(timezone=True), server_default=func.now())
    patient = relationship("Patient", backref="education_cards")

    # ── v4: Provenance footer (mandatory per §12A) ──
    evidence_source = Column(Text, nullable=True)  # "📋 Based on: ADA Guidelines 2026"
    source_url = Column(Text, nullable=True)
    was_translated = Column(Boolean, default=False)
    original_language = Column(String(35), nullable=True)

    # ── v4: Content metadata ──
    action_item = Column(Text, nullable=True)  # English fallback (legacy + EN locale)
    action_item_ru = Column(Text, nullable=True)
    action_item_uz = Column(Text, nullable=True)
    emoji_header = Column(String(10), nullable=True)  # e.g., "💊" or "🏃"
    related_emoji_sticker = Column(String(20), nullable=True)
    read_time_minutes = Column(Integer, nullable=True)

    # ── v4: Safety metadata ──
    icd10_match = Column(String(20), nullable=True)  # which ICD-10 code matched
    retraction_status = Column(String(30), default="CLEAR")
    firewall_status = Column(String(20), default="PASSED")  # PASSED | FLAGGED | REJECTED
    slot_label = Column(String(30), nullable=True)  # morning | midday | evening
    burden_level = Column(String(20), nullable=True)  # full | reduced | minimal | comfort_only

    # ── v4: Engagement tracking ──
    was_helpful = Column(Boolean, nullable=True)
    was_bookmarked = Column(Boolean, default=False)
    read_duration_seconds = Column(Integer, nullable=True)
