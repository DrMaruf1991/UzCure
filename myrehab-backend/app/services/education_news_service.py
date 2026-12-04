import logging
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import List, Optional
from sqlalchemy.exc import SQLAlchemyError
from app.models.doctor_journal_feed import DoctorJournalFeed
from app.models.doctor_board_question import DoctorBoardQuestion
from app.models.doctor_study_stat import DoctorStudyStat
from app.models.patient_education_card import PatientEducationCard
from app.models.patient_learning_stat import PatientLearningStat
from app.services.content_identity import dedupe_by, journal_identity
from app.services.myhub_scope import SpecialtyScope, content_terms, first_in_scope

logger = logging.getLogger(__name__)


def _default_doctor_stats(doctor_id: int):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=0,
        doctor_id=doctor_id,
        streak_days=0,
        total_answered=0,
        correct_answers=0,
        accuracy_percent=0.0,
        weakest_topic=None,
        best_topic=None,
        last_study_date=None,
        created_at=now,
        updated_at=now,
    )


# ═══════════════════════════════════════════════════════════════════
# DOCTOR SERVICES
# ═══════════════════════════════════════════════════════════════════


def get_doctor_journal_feed(
    db: Session, doctor_id: int, specialty: Optional[str] = None, limit: int = 20
) -> List[DoctorJournalFeed]:
    """Legacy: direct DB query without pipeline processing."""
    query = db.query(DoctorJournalFeed).filter(DoctorJournalFeed.doctor_id == doctor_id)
    if specialty:
        query = query.filter(DoctorJournalFeed.specialty == specialty)
    return query.order_by(DoctorJournalFeed.created_at.desc()).limit(limit).all()


def get_doctor_journal_feed_with_pipeline(
    db: Session,
    doctor_id: int,
    specialty: Optional[str] = None,
    country: Optional[str] = None,
    limit: int = 20,
    *,
    scope: "SpecialtyScope",
) -> List[DoctorJournalFeed]:
    """
    v4 Evidence Pipeline: Fetches journal feed with deterministic pre-processing.

    Pipeline steps:
    1. Fetch raw feed items from DB
    2. Run RetractionPreFilter — block retracted, flag EOC
    3. Attach AppraisalEnrichment signals if not already cached
    4. Attach FormularyEngine availability if drugs mentioned and country known
    5. Filter out BLOCKED items
    6. Return enriched items
    """
    from app.services.retraction_prefilter import RetractionPreFilter
    from app.services.appraisal_enrichment import AppraisalEnrichment

    # 1. Fetch raw items — only those in the doctor's CURRENT specialty scope.
    # Rows are written per doctor at ingestion time; filtering by doctor id alone
    # kept serving rows ingested for a previous specialty after it changed.
    query = db.query(DoctorJournalFeed).filter(DoctorJournalFeed.doctor_id == doctor_id)
    query = query.order_by(DoctorJournalFeed.created_at.desc(), DoctorJournalFeed.id.desc())
    narrowed = content_terms(specialty) if specialty else None

    def _tags(row):
        if narrowed is not None and not (content_terms(row.specialty) & narrowed):
            return None
        return row.specialty

    items = first_in_scope(query, _tags, scope, limit + 10)

    # The same article can be ingested more than once — production holds two
    # titles twice in doctor 1's feed, on rows whose source_pmid is empty, so
    # neither the primary key nor the identifier column separates them. Newest
    # first is already the order above, so the surviving row is the newest.
    items = dedupe_by(items, journal_identity)

    retraction_filter = RetractionPreFilter()
    appraisal = AppraisalEnrichment()
    enriched = []

    for item in items:
        article_dict = {
            "source_pmid": item.source_pmid,
            "source_doi": item.source_doi,
            "title": item.title,
            "abstract_text": item.summary_html_en or "",
            "publication_type": [],
            "mesh_terms": [],
            "retraction_status": item.retraction_status,
        }

        # 2. Retraction pre-filter
        article_dict = retraction_filter.filter_article(article_dict, db)

        if retraction_filter.is_blocked(article_dict):
            # Update DB record to reflect block
            if item.retraction_status != article_dict.get("retraction_status"):
                item.retraction_status = article_dict["retraction_status"]
                item.retraction_reason = article_dict.get("retraction_reason")
                item.retraction_date = article_dict.get("retraction_date")
            continue  # Skip blocked items

        # Propagate retraction metadata to DB record
        if article_dict.get("retraction_status") != "CLEAR":
            item.retraction_status = article_dict["retraction_status"]
            item.eoc_note = article_dict.get("eoc_note")
            item.correction_doi = article_dict.get("correction_doi")
            item.correction_note = article_dict.get("correction_note")

        # 3. Appraisal enrichment (if not already cached)
        if not item.appraisal_signals:
            article_dict = appraisal.enrich_article(article_dict, db)
            signals = article_dict.get("appraisal_signals", {})
            item.appraisal_signals = signals
            item.evidence_level_cebm = signals.get("evidence_level_cebm")
            item.rob_proxy = signals.get("rob_proxy") or item.rob_proxy
            item.amstar2_proxy = signals.get("amstar2_proxy")
            item.agree2_proxy = signals.get("agree2_proxy")
            item.coi_flag = signals.get("coi_flag")
            item.registered = signals.get("registered")
            item.registration_id = signals.get("registration_id")
            item.outcome_switching_flag = signals.get("outcome_switching_flag")
            item.multicenter = signals.get("multicenter")
            item.follow_up_months = signals.get("follow_up_months")
            item.endpoint_type = signals.get("endpoint_type")
            item.harms_reported = signals.get("harms_reported")

        # 4. Formulary lookup (if country known and drugs mentioned)
        if country and not item.availability_data:
            try:
                from app.services.formulary_engine import FormularyEngine

                formulary = FormularyEngine()
                avail = formulary.check_availability_for_article(article_dict, country, db)
                if avail:
                    item.availability_data = avail
            except Exception:
                pass  # formulary tables may not exist yet

        # Auto-assign tag from study design
        if not item.tag and item.appraisal_signals:
            design = item.appraisal_signals.get("study_design", "")
            tag_map = {
                "RCT": "RCT",
                "SR_MA": "META",
                "practice_guideline": "GUIDE",
                "case_report": "CASE",
                "case_series": "CASE",
                "narrative_review": "REV",
            }
            item.tag = tag_map.get(design, "STUDY")

        enriched.append(item)

    # Commit enrichment updates
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.warning("journal_feed_enrichment_commit_failed", exc_info=True)

    return enriched[:limit]


def _own_journal_item(
    db: Session, feed_id: int, doctor_id: int, scope: "SpecialtyScope"
) -> Optional[DoctorJournalFeed]:
    """The doctor's own feed row, only while it is in their specialty scope."""
    feed = (
        db.query(DoctorJournalFeed)
        .filter(DoctorJournalFeed.id == feed_id, DoctorJournalFeed.doctor_id == doctor_id)
        .first()
    )
    if feed is None or not scope.matches(feed.specialty):
        return None
    return feed


def mark_journal_read(
    db: Session, feed_id: int, doctor_id: int, *, scope: "SpecialtyScope"
) -> Optional[DoctorJournalFeed]:
    feed = _own_journal_item(db, feed_id, doctor_id, scope)
    if feed:
        feed.is_read = True
        feed.read_at = func.now()
        db.commit()
        db.refresh(feed)
    return feed


def set_journal_saved(
    db: Session, feed_id: int, doctor_id: int, saved: bool, *, scope: "SpecialtyScope"
) -> Optional[DoctorJournalFeed]:
    """Save or unsave a news item for the doctor (MyHub "Saved" tab)."""
    feed = _own_journal_item(db, feed_id, doctor_id, scope)
    if feed:
        feed.is_saved = bool(saved)
        db.commit()
        db.refresh(feed)
    return feed


def get_doctor_board_questions(
    db: Session, doctor_id: int, limit: int = 5, *, scope: "SpecialtyScope"
) -> List[DoctorBoardQuestion]:
    query = (
        db.query(DoctorBoardQuestion)
        .filter(DoctorBoardQuestion.doctor_id == doctor_id)
        .order_by(DoctorBoardQuestion.created_at.desc(), DoctorBoardQuestion.id.desc())
    )
    return first_in_scope(query, lambda row: row.specialty, scope, limit)


def submit_board_question_answer(
    db: Session,
    question_id: int,
    doctor_id: int,
    selected_option: str,
    *,
    scope: "SpecialtyScope",
):
    question = (
        db.query(DoctorBoardQuestion)
        .filter(DoctorBoardQuestion.id == question_id, DoctorBoardQuestion.doctor_id == doctor_id)
        .first()
    )
    if not question or not scope.matches(question.specialty):
        return None
    correct_answer = getattr(question, "correct_option", None) or getattr(
        question, "correct_answer", None
    )
    if not correct_answer:
        return None
    is_correct = selected_option.upper() == str(correct_answer).upper()
    question.is_answered = True
    question.answered_at = func.now()
    if hasattr(question, "is_correct"):
        question.is_correct = is_correct
    if hasattr(question, "answered_correctly"):
        question.answered_correctly = is_correct
    if hasattr(question, "selected_option"):
        question.selected_option = selected_option.upper()
    db.commit()
    db.refresh(question)

    # Keep answer flow operational even if stats table is temporarily unavailable.
    try:
        stat = db.query(DoctorStudyStat).filter(DoctorStudyStat.doctor_id == doctor_id).first()
        if not stat:
            stat = DoctorStudyStat(doctor_id=doctor_id)
            db.add(stat)
            db.flush()
        stat.total_answered = (stat.total_answered or 0) + 1
        stat.correct_answers = (stat.correct_answers or 0) + (1 if is_correct else 0)
        if stat.total_answered > 0:
            stat.accuracy_percent = (stat.correct_answers / stat.total_answered) * 100.0
        stat.last_study_date = func.now()
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.warning(
            "doctor_stats_update_skipped",
            extra={"doctor_id": doctor_id, "question_id": question_id},
        )

    return question


def get_doctor_study_stats(db: Session, doctor_id: int) -> Optional[DoctorStudyStat]:
    try:
        stat = db.query(DoctorStudyStat).filter(DoctorStudyStat.doctor_id == doctor_id).first()
        if stat:
            return stat
        stat = DoctorStudyStat(doctor_id=doctor_id)
        db.add(stat)
        db.commit()
        db.refresh(stat)
        return stat
    except SQLAlchemyError:
        db.rollback()
        logger.warning("doctor_stats_fallback_mode", extra={"doctor_id": doctor_id})
        return _default_doctor_stats(doctor_id)


# ═══════════════════════════════════════════════════════════════════
# PATIENT SERVICES
# ═══════════════════════════════════════════════════════════════════


def get_patient_education_cards(db: Session, patient_id: int, limit: int = 10) -> List[PatientEducationCard]:
    return get_patient_education_cards_with_pipeline(db, patient_id, limit=limit)


def get_patient_education_cards_with_pipeline(
    db: Session, patient_id: int, patient_ctx: Optional[dict] = None,
    slot: Optional[str] = None, limit: int = 10,
) -> List[PatientEducationCard]:
    """Deliver only exact content authorized against current retrieved evidence.

    Automated badges and hardcoded clinical filters cannot substitute for a
    clinician's content-bound review. Records remain available to that doctor.
    """
    from app.services.patient_education_authority import card_is_authorized
    query = db.query(PatientEducationCard).filter(PatientEducationCard.patient_id == patient_id)
    if slot:
        query = query.filter(PatientEducationCard.slot_label == slot)
    items = query.order_by(PatientEducationCard.delivered_at.desc()).limit(limit).all()
    return [card for card in items if card_is_authorized(db, card)]


def get_patient_education_history(
    db: Session,
    patient_id: int,
    limit: int = 20,
    offset: int = 0,
) -> tuple[List[PatientEducationCard], int]:
    base_query = db.query(PatientEducationCard).filter(
        PatientEducationCard.patient_id == patient_id,
        PatientEducationCard.is_read == True,
    )
    total = base_query.count()
    items = (
        base_query.order_by(
            PatientEducationCard.read_at.desc().nullslast(),
            PatientEducationCard.delivered_at.desc(),
        )
        .offset(offset)
        .limit(limit)
        .all()
    )
    from app.services.patient_education_authority import card_is_authorized
    return [card for card in items if card_is_authorized(db, card)], total


def update_card_read_state(
    db: Session, card: PatientEducationCard, is_read: bool
) -> PatientEducationCard:
    from app.services.patient_education_authority import card_is_authorized
    if not card_is_authorized(db, card):
        return None
    was_read = bool(card.is_read)
    card.is_read = is_read
    card.read_at = func.now() if is_read else None

    stat = (
        db.query(PatientLearningStat)
        .filter(PatientLearningStat.patient_id == card.patient_id)
        .first()
    )
    if not stat:
        stat = PatientLearningStat(patient_id=card.patient_id)
        db.add(stat)
        db.flush()

    if is_read and not was_read:
        stat.articles_read_this_month = (stat.articles_read_this_month or 0) + 1
        stat.total_articles_read = (stat.total_articles_read or 0) + 1
        stat.last_read_date = func.now()

    db.commit()
    db.refresh(card)
    return card


def mark_card_read(db: Session, card_id: int, patient_id: int) -> Optional[PatientEducationCard]:
    card = (
        db.query(PatientEducationCard)
        .filter(PatientEducationCard.id == card_id, PatientEducationCard.patient_id == patient_id)
        .first()
    )
    if card:
        card = update_card_read_state(db, card, True)
    return card


def mark_card_unread(db: Session, card_id: int, patient_id: int) -> Optional[PatientEducationCard]:
    card = (
        db.query(PatientEducationCard)
        .filter(
            PatientEducationCard.id == card_id,
            PatientEducationCard.patient_id == patient_id,
        )
        .first()
    )
    if card:
        card = update_card_read_state(db, card, False)
    return card


def update_card_reaction(
    db: Session,
    card_id: int,
    patient_id: int,
    reaction: Optional[str],
) -> Optional[PatientEducationCard]:
    card = (
        db.query(PatientEducationCard)
        .filter(
            PatientEducationCard.id == card_id,
            PatientEducationCard.patient_id == patient_id,
        )
        .first()
    )
    if not card:
        return None
    from app.services.patient_education_authority import card_is_authorized
    if not card_is_authorized(db, card):
        return None
    card.reaction = reaction
    db.commit()
    db.refresh(card)
    return card


def get_patient_learning_stats(db: Session, patient_id: int) -> Optional[PatientLearningStat]:
    try:
        stat = (
            db.query(PatientLearningStat)
            .filter(PatientLearningStat.patient_id == patient_id)
            .first()
        )
        if stat:
            return stat
        stat = PatientLearningStat(patient_id=patient_id)
        db.add(stat)
        db.commit()
        db.refresh(stat)
        return stat
    except SQLAlchemyError:
        db.rollback()
        logger.warning("patient_learning_stats_fallback_mode", extra={"patient_id": patient_id})
        return None
