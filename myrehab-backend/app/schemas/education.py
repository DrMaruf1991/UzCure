from datetime import datetime
from typing import List, Optional, Literal
from pydantic import BaseModel, ConfigDict, Field


# --- DOCTOR JOURNAL FEED ---
class DoctorJournalFeedBase(BaseModel):
    specialty: Optional[str] = None
    source_pmid: Optional[str] = None
    source_doi: Optional[str] = None
    title: str
    title_uz: Optional[str] = None
    title_ru: Optional[str] = None
    authors_short: Optional[str] = None
    journal_name: Optional[str] = None
    pub_date: Optional[str] = None
    summary_html_en: Optional[str] = None
    summary_html_ru: Optional[str] = None
    summary_html_uz: Optional[str] = None
    clinical_bottom_line_en: Optional[str] = None
    clinical_bottom_line_ru: Optional[str] = None
    clinical_bottom_line_uz: Optional[str] = None
    evidence_level: Optional[str] = None
    study_design: Optional[str] = None
    sample_size: Optional[int] = None
    blinding_status: Optional[str] = None
    rob_proxy: Optional[str] = None
    retraction_status: str = "CLEAR"
    is_read: bool = False
    is_saved: bool = False

    # ── v4: Appraisal signals (upstream pre-scored) ──
    appraisal_signals: Optional[dict] = None
    quality_narrative_en: Optional[str] = None
    quality_narrative_ru: Optional[str] = None
    quality_narrative_uz: Optional[str] = None
    evidence_level_cebm: Optional[str] = None
    amstar2_proxy: Optional[str] = None
    agree2_proxy: Optional[str] = None
    coi_flag: Optional[bool] = None
    registered: Optional[bool] = None
    registration_id: Optional[str] = None
    outcome_switching_flag: Optional[bool] = None
    multicenter: Optional[bool] = None
    follow_up_months: Optional[float] = None
    endpoint_type: Optional[str] = None
    harms_reported: Optional[bool] = None

    # ── v4: Retraction metadata ──
    eoc_note: Optional[str] = None
    correction_doi: Optional[str] = None
    correction_note: Optional[str] = None

    # ── v4: Formulary / availability ──
    availability_data: Optional[list] = None

    # ── v4: UI binding fields ──
    tag: Optional[str] = None
    relevance_to_doctor: Optional[str] = None
    relevance_to_doctor_uz: Optional[str] = None
    relevance_to_doctor_ru: Optional[str] = None
    patient_impact: Optional[dict] = None
    limitations_note: Optional[str] = None
    limitations_note_uz: Optional[str] = None
    limitations_note_ru: Optional[str] = None
    read_time_minutes: Optional[int] = None
    open_access: Optional[bool] = None
    slot_label: Optional[str] = None


class DoctorJournalFeedResponse(DoctorJournalFeedBase):
    id: int
    doctor_id: int
    read_at: Optional[datetime] = None
    created_at: datetime
    # S10: the locale the localized fields are served in ("en" | "ru" | "uz"), and the one
    # the reader asked for. The `*_uz` texts are Uzbek Latin as written: a uz-Cyrl reader
    # gets served_locale "uz", requested_locale "uz-Cyrl" (no runtime transliteration, F-06).
    served_locale: Optional[str] = None
    requested_locale: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)


# --- DOCTOR BOARD QUESTION ---
class DoctorBoardQuestionBase(BaseModel):
    specialty: Optional[str] = None
    scenario_en: Optional[str] = None
    scenario_ru: Optional[str] = None
    scenario_uz: Optional[str] = None
    question_en: Optional[str] = None
    question_ru: Optional[str] = None
    question_uz: Optional[str] = None
    option_a_en: Optional[str] = None
    option_b_en: Optional[str] = None
    option_c_en: Optional[str] = None
    option_d_en: Optional[str] = None
    option_a_ru: Optional[str] = None
    option_b_ru: Optional[str] = None
    option_c_ru: Optional[str] = None
    option_d_ru: Optional[str] = None
    option_a_uz: Optional[str] = None
    option_b_uz: Optional[str] = None
    option_c_uz: Optional[str] = None
    option_d_uz: Optional[str] = None
    correct_option: Optional[str] = None
    explanation_en: Optional[str] = None
    explanation_ru: Optional[str] = None
    explanation_uz: Optional[str] = None
    pmid_reference: Optional[str] = None
    difficulty_proxy: Optional[int] = 1

    # ── v4: Generation metadata ──
    generation_reason: Optional[str] = None  # weak_topic | core | adjacent | wildcard | review
    slot_label: Optional[str] = None
    reference: Optional[str] = None  # REAL, NAMED source
    high_yield_pearl: Optional[str] = None
    high_yield_pearl_ru: Optional[str] = None
    high_yield_pearl_uz: Optional[str] = None
    domain: Optional[str] = None
    topic_tags: Optional[List[str]] = None


class DoctorBoardQuestionResponse(DoctorBoardQuestionBase):
    id: int
    doctor_id: int
    is_answered: bool = False
    is_correct: Optional[bool] = None
    answered_at: Optional[datetime] = None
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class SubmitAnswerRequest(BaseModel):
    selected_option: str  # A, B, C, D


class SubmitAnswerResponse(BaseModel):
    is_correct: bool
    correct_option: str
    explanation: Optional[str] = None
    explanation_ru: Optional[str] = None
    explanation_uz: Optional[str] = None


# --- DOCTOR STUDY STAT ---
class DoctorStudyStatResponse(BaseModel):
    id: int
    doctor_id: int
    study_streak_days: int = Field(validation_alias="streak_days")
    questions_answered: int = Field(validation_alias="total_answered")
    accuracy_percent: float
    weakest_topic: Optional[str] = None
    last_study_date: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)


# --- PATIENT EDUCATION CARD ---
class PatientEducationCardBase(BaseModel):
    applicable_condition: Optional[str] = None
    applicable_medication: Optional[str] = None
    theme_type: str
    title_en: Optional[str] = None
    title_ru: Optional[str] = None
    title_uz: Optional[str] = None
    content_en: Optional[str] = None
    content_ru: Optional[str] = None
    content_uz: Optional[str] = None
    reading_level: Optional[str] = None
    is_read: bool = False
    reaction: Optional[str] = None

    # ── v4: Provenance footer (mandatory per §12A) ──
    evidence_source: Optional[str] = None
    source_url: Optional[str] = None
    was_translated: bool = False
    original_language: Optional[str] = None

    # ── v4: Content metadata ──
    action_item: Optional[str] = None
    action_item_ru: Optional[str] = None
    action_item_uz: Optional[str] = None
    emoji_header: Optional[str] = None
    related_emoji_sticker: Optional[str] = None
    read_time_minutes: Optional[int] = None

    # ── v4: Engagement ──
    was_helpful: Optional[bool] = None
    was_bookmarked: bool = False
    slot_label: Optional[str] = None
    burden_level: Optional[str] = None
    firewall_status: Optional[str] = None


class PatientEducationCardResponse(PatientEducationCardBase):
    id: int
    patient_id: int
    read_at: Optional[datetime] = None
    delivered_at: datetime
    model_config = ConfigDict(from_attributes=True)


# --- PATIENT LEARNING STAT ---
class PatientLearningStatResponse(BaseModel):
    id: int
    patient_id: int
    learning_streak_days: int
    articles_read_this_month: int
    total_articles_read: int
    interested_topics: Optional[List[str]] = []
    last_read_date: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)


class PatientEducationReactionRequest(BaseModel):
    reaction: Optional[Literal["like", "dislike", "confused"]] = None


class PatientEducationFeedbackRequest(BaseModel):
    was_helpful: Optional[bool] = None
    was_bookmarked: Optional[bool] = None


class PatientEducationReadSyncItem(BaseModel):
    card_id: int
    is_read: bool


class PatientEducationReadSyncRequest(BaseModel):
    items: List[PatientEducationReadSyncItem]


class PatientEducationHistoryResponse(BaseModel):
    total: int
    limit: int
    offset: int
    cards: List[PatientEducationCardResponse]
