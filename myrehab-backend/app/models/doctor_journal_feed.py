from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    DateTime,
    ForeignKey,
    Boolean,
    JSON,
    Float,
    SmallInteger,
    func,
)
from sqlalchemy.orm import relationship
from app.db.database import Base


class DoctorJournalFeed(Base):
    __tablename__ = "doctor_journal_feeds"
    id = Column(Integer, primary_key=True, index=True)
    doctor_id = Column(
        Integer, ForeignKey("doctors.id", ondelete="CASCADE"), nullable=False, index=True
    )
    specialty = Column(String(100), nullable=True)
    source_pmid = Column(String(50), nullable=True)
    source_doi = Column(String(200), nullable=True)
    title = Column(Text, nullable=False)  # English (PubMed source); uz/ru below
    title_uz = Column(Text, nullable=True)
    title_ru = Column(Text, nullable=True)
    authors_short = Column(String(200), nullable=True)
    journal_name = Column(String(200), nullable=True)
    pub_date = Column(String(50), nullable=True)
    summary_html_en = Column(Text, nullable=True)
    summary_html_ru = Column(Text, nullable=True)
    summary_html_uz = Column(Text, nullable=True)
    clinical_bottom_line_en = Column(Text, nullable=True)
    clinical_bottom_line_ru = Column(Text, nullable=True)
    clinical_bottom_line_uz = Column(Text, nullable=True)
    evidence_level = Column(String(50), nullable=True)
    study_design = Column(String(100), nullable=True)
    sample_size = Column(Integer, nullable=True)
    blinding_status = Column(String(50), nullable=True)
    rob_proxy = Column(String(50), nullable=True)
    retraction_status = Column(String(50), default="CLEAR")
    is_read = Column(Boolean, default=False)
    read_at = Column(DateTime(timezone=True), nullable=True)
    is_saved = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    # v1057: which prompt version wrote this row's briefing text. NULL means it
    # predates the column, i.e. it was written by the prompt that framed every
    # article as rehabilitation regardless of the doctor's specialty. The
    # backfill selects on this and skips rows it has already rewritten.
    briefing_version = Column(SmallInteger, nullable=True)
    doctor = relationship("Doctor", backref="journal_feeds")

    # ── v4: Appraisal signals (upstream pre-scored, NO LLM) ──
    appraisal_signals = Column(JSON, nullable=True)  # Full appraisal_signals{} dict
    quality_narrative_en = Column(Text, nullable=True)
    quality_narrative_ru = Column(Text, nullable=True)
    quality_narrative_uz = Column(Text, nullable=True)
    evidence_level_cebm = Column(
        String(30), nullable=True
    )  # Oxford CEBM "1a"/"2b" or sentinel "not_classified"
    amstar2_proxy = Column(
        String(20), nullable=True
    )  # for SR/MA: "high"|"moderate"|"low"|"critically_low"
    agree2_proxy = Column(String(20), nullable=True)  # for guidelines: "high"|"moderate"|"low"
    coi_flag = Column(Boolean, nullable=True)  # True if industry-funded
    registered = Column(Boolean, nullable=True)  # trial pre-registration
    registration_id = Column(String(20), nullable=True)  # NCT ID
    outcome_switching_flag = Column(Boolean, nullable=True)
    multicenter = Column(Boolean, nullable=True)
    follow_up_months = Column(Float, nullable=True)
    endpoint_type = Column(String(30), nullable=True)
    harms_reported = Column(Boolean, nullable=True)

    # ── v4: Retraction metadata ──
    eoc_note = Column(Text, nullable=True)  # Expression of Concern note
    correction_doi = Column(String(200), nullable=True)
    correction_note = Column(Text, nullable=True)
    retraction_reason = Column(Text, nullable=True)
    retraction_date = Column(String(30), nullable=True)

    # ── v4: Formulary / availability data ──
    availability_data = Column(JSON, nullable=True)  # [{item_name, available, status, ...}]

    # ── v4: LLM output fields (for UI binding) ──
    tag = Column(String(20), nullable=True)  # RCT, META, GUIDE, ALERT, REV, CASE, STUDY
    relevance_to_doctor = Column(Text, nullable=True)  # English; uz/ru below
    relevance_to_doctor_uz = Column(Text, nullable=True)
    relevance_to_doctor_ru = Column(Text, nullable=True)
    patient_impact = Column(JSON, nullable=True)  # {count, drug_involved, message}
    limitations_note = Column(Text, nullable=True)  # English; uz/ru below
    limitations_note_uz = Column(Text, nullable=True)
    limitations_note_ru = Column(Text, nullable=True)
    read_time_minutes = Column(Integer, nullable=True)
    open_access = Column(Boolean, nullable=True)
    slot_label = Column(String(30), nullable=True)  # morning_briefing, midday_update, etc.
