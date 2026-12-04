"""The patient's "MyDisease" screen — one call, the whole page.

"Your whole case history, explained clearly" is four things stacked on one
scroll: what happened to me, where I am in recovery, the questions everybody
asks, and why any of this is addressed to me in particular.

Every one of those was unreachable before this endpoint:

  * WHAT HAPPENED TO ME. The plain-language explainer already exists twice —
    as a generated `PatientEducationCard` with `theme_type="condition_explainer"`
    and as a curated `EducationEntry` with `category="condition"` — and neither
    could be asked for. `GET /api/patient/learning/cards` is a slot-rotated
    daily feed that returns a condition explainer only when today's rotation
    happens to land on one, and `GET /api/patient/education` has no category
    ordering that puts it first.
  * WHERE YOU ARE. `GET /api/patient/plan` carries the phase, but nothing
    patient-facing carried the DAY, and `GET /api/patient/progress` — the only
    route that reads `RehabProgress` — CREATES the row when it is missing.
    A screen read must not open a patient's clinical progress record, so the
    day is computed here without touching the table.
  * COMMON QUESTIONS and WHY THIS APPLIES TO YOU. Neither existed at all.

Same one-request-per-screen shape as `/api/patient/care-team` and
`/api/patient/about-safety`. It is also the cheaper call: `GET
/api/patient/education` serialises the FULL body of every matched article to
render a list, where this screen needs one summary and a column of titles —
the bodies stay behind `GET /api/patient/education/{education_id}`, which the
"Read · N minutes" button already calls and which is already deployed.

NO CLINICAL PROSE IS SYNTHESISED HERE. The design's encouragement paragraph
("Most people in this stage start walking further without help") has no
patient-safe source: everything on `rehab_phases` is written for a clinician
(`prohibited_interventions`, `max_pain_threshold`, criteria strings). So the
stage is returned as numbers plus the phase's own name, and `basis` is a list
of KEYS rather than a rendered sentence — the same rule `patient_teach_back`
states for text a low-literacy reader has to receive in their own language.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, get_user_id_as_int, require_patient

# Reused wholesale rather than re-derived: these already decide which articles
# belong to this patient, and a second matching rule here is how the education
# list and this screen would start disagreeing about what the patient's
# condition is.
from app.api.endpoints.patient_education import (
    PatientEducationProfile,
    _fetch_education_entries,
    build_patient_education_profile,
    get_content_by_language,
    get_patient_context_plan,
)
from app.core.clinic_time import CLINIC_TZ, clinic_today
from app.core.encryption import safe_text
from app.db.database import get_db
from app.models.patient import Patient
from app.models.patient_education_card import PatientEducationCard
from app.models.rehab_plan import RehabPlan
from app.models.rehab_progress import RehabProgress

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/patient", tags=["Patient App"])

# Conventional adult reading speed, used only when the content did not come
# with its own estimate. The generator stamps `read_time_minutes` on the cards
# it writes; the curated registry has no such column.
_WORDS_PER_MINUTE = 200

# How much of the article the hero card shows before the "Read" button.
_SUMMARY_CHARS = 240

# The design shows three questions; more are returned so the screen can offer
# "show more" without a second round trip, and fewer are returned when the
# registry simply has less to say about this condition.
_MAX_QUESTIONS = 6

# Facts the matching actually used, named rather than rendered so the client
# writes the sentence in the patient's own language. Closed set.
_BASIS_DIAGNOSIS = "diagnosis"
_BASIS_STAGE = "recovery_stage"
_BASIS_DAY = "recovery_day"
_BASIS_MEDICATIONS = "medications"


class DiseaseExplainer(BaseModel):
    """The "What happened to me?" card."""

    title: str
    summary: str
    read_minutes: int
    # Which detail endpoint the "Read" button must call. Exactly one id is set:
    #   "card"     -> POST /api/patient/learning/cards/{card_id}/read
    #   "registry" -> GET  /api/patient/education/{education_id}
    source: str
    card_id: Optional[int] = None
    education_id: Optional[str] = None


class DiseaseStage(BaseModel):
    """The "WHERE YOU ARE" band."""

    current: int
    total: int
    name: Optional[str] = None
    # Calendar days since recovery started, NOT days the patient logged. See
    # `_recovery_day`.
    day: Optional[int] = None


class DiseaseQuestion(BaseModel):
    """One "COMMON QUESTIONS" row."""

    education_id: str
    question: str
    # safety | condition | medication | lifestyle | pacing — the row's icon.
    category: str


class DiseasePersonalization(BaseModel):
    """The "Why this applies to you" footer and its PERSONALIZED badge."""

    # False when the content shown is generic registry material that matched
    # nothing about this patient. The badge must follow this and not the
    # presence of the section.
    is_personalized: bool
    diagnosis: Optional[str] = None
    basis: List[str]


class MyDiseaseResponse(BaseModel):
    explainer: Optional[DiseaseExplainer] = None
    stage: Optional[DiseaseStage] = None
    questions: List[DiseaseQuestion]
    personalization: DiseasePersonalization


def _resolve_patient(db: Session, user_id: int, clinic_id: int) -> Patient:
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail="Patient profile not found")
    return patient


def _clinic_date(value: datetime | date | None) -> Optional[date]:
    """Calendar day of a stored timestamp in the CLINIC's timezone.

    Naive datetimes are read as UTC — which is what the containers store and
    what SQLite hands back — rather than left to `astimezone`, which would
    otherwise interpret them in whatever timezone the process happens to run in.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(CLINIC_TZ).date()
    return value


def recovery_start_date(db: Session, patient: Patient, plan: Optional[RehabPlan]) -> Optional[date]:
    """The calendar day recovery began, in the clinic's timezone.

    Public because the Natija screen prints the same fact as "Since 14 July"
    while this screen prints it as "Day 34". Two derivations of one date is how
    the two screens end up disagreeing by a day about when the stroke happened.
    """
    # Scoped by patient_id alone, like `/api/patient/progress`: rehab_progress
    # holds one row per patient (a unique constraint), so a patient enrolled in
    # two clinics shares it and a clinic_id filter would find nothing.
    start = (
        db.query(RehabProgress.plan_start_date)
        .filter(RehabProgress.patient_id == patient.id)
        .scalar()
    )
    if start is None and plan is not None:
        start = _clinic_date(plan.actual_start_date or plan.planned_start_date or plan.approved_at)
    if start is None:
        start = _clinic_date(getattr(patient, "enrolled_at", None))
    return start


def _recovery_day(db: Session, patient: Patient, plan: Optional[RehabPlan]) -> Optional[int]:
    """Which day of recovery the patient is on, counted on the calendar.

    Deliberately NOT `RehabProgress.current_day`: that column only moves when
    the patient calls `POST /api/patient/progress/complete-day`, so a patient
    who stopped logging for a week would be told they are on day 27 of a stroke
    they had 34 days ago. On a screen whose whole promise is "your case
    history, explained clearly", elapsed time is the honest number.

    Read-only on purpose. `GET /api/patient/progress` inserts a RehabProgress
    row as a side effect of being read; opening an explainer must not create a
    patient's clinical progress record.
    """
    start = recovery_start_date(db, patient, plan)
    if start is None:
        return None
    # Day 1 is the start date itself. A clock skew that puts the start in the
    # future must not render as "Day 0" or a negative day.
    return max(1, (clinic_today() - start).days + 1)


def _summarise(text: str) -> str:
    """The first sentences of the article, trimmed to what the card shows."""
    body = " ".join((text or "").split())
    if len(body) <= _SUMMARY_CHARS:
        return body
    window = body[:_SUMMARY_CHARS]
    # Prefer a real sentence end; fall back to a word boundary so the card
    # never cuts a word in half.
    cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
    if cut > _SUMMARY_CHARS // 2:
        return window[: cut + 1]
    cut = window.rfind(" ")
    return (window[:cut] if cut > 0 else window).rstrip(",;:") + "…"


def _read_minutes(text: str) -> int:
    return max(1, round(len((text or "").split()) / _WORDS_PER_MINUTE))


def _card_text(card: PatientEducationCard, lang: str) -> tuple[str, str]:
    """Title and body in the requested language, falling back to English.

    The cards table has no Cyrillic-Uzbek columns, so `uz-Cyrl` readers get the
    Latin-Uzbek text — which they can read — rather than English.
    """
    key = "uz" if lang.startswith("uz") else lang
    title = getattr(card, f"title_{key}", None) or card.title_en or ""
    content = getattr(card, f"content_{key}", None) or card.content_en or ""
    return str(title), str(content)


def _profile(db: Session, patient: Patient, plan: Optional[RehabPlan]):
    """The clinical snapshot the matching runs on, or an empty one.

    `build_patient_education_profile` reads `diagnosis` straight off the row.
    Those columns are encrypted, and a row written under a key generation that
    has since rotated raises on attribute access — the failure `safe_text`
    exists for. `/api/patient/education` survives it because the whole endpoint
    is wrapped in a last-resort `except`; here the stage band and the generated
    explainer come from unencrypted tables and stay correct, so the page
    degrades to "not personalized" instead of 500ing.
    """
    try:
        return build_patient_education_profile(db, patient, plan)
    except Exception:  # noqa: BLE001 — unreadable ciphertext must not take the page down
        logger.warning("my_disease_profile_unreadable", exc_info=False)
        return PatientEducationProfile(
            condition_codes=(),
            diagnoses=(),
            comorbidities=(),
            medications=(),
            allergies=(),
            abnormal_labs=(),
            recovery_phase=None,
        )


def _explainer_from_card(db: Session, patient_id: int, lang: str) -> Optional[DiseaseExplainer]:
    """The patient's own generated condition explainer, if one passed safety.

    Same two gates the learning feed applies before showing a card to a
    patient: the content firewall, and the retraction check on its source.
    """
    # patient_education_cards has no clinic column; the patient row was already
    # resolved for the authenticated clinic, which is the same scoping the
    # learning feed uses to read this table.
    card = (
        db.query(PatientEducationCard)
        .filter(
            PatientEducationCard.patient_id == patient_id,
            PatientEducationCard.theme_type == "condition_explainer",
            or_(
                PatientEducationCard.firewall_status == "PASSED",
                PatientEducationCard.firewall_status.is_(None),
            ),
            or_(
                PatientEducationCard.retraction_status == "CLEAR",
                PatientEducationCard.retraction_status.is_(None),
            ),
        )
        .order_by(PatientEducationCard.delivered_at.desc(), PatientEducationCard.id.desc())
        .first()
    )
    if card is None:
        return None
    title, content = _card_text(card, lang)
    if not content:
        return None
    return DiseaseExplainer(
        title=title or "",
        summary=_summarise(content),
        read_minutes=card.read_time_minutes or _read_minutes(content),
        source="card",
        card_id=card.id,
    )


@router.get("/my-disease", response_model=MyDiseaseResponse)
def get_my_disease(
    lang: str = Query("en", description="Language: en, ru, uz, uz-Cyrl"),
    current_user=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Everything the MyDisease screen renders, in one call."""
    patient = _resolve_patient(db, get_user_id_as_int(current_user), clinic_id)
    plan = get_patient_context_plan(db, patient.id, clinic_id)
    profile = _profile(db, patient, plan)

    # ---- WHERE YOU ARE -----------------------------------------------------
    stage: Optional[DiseaseStage] = None
    if plan is not None:
        from app.core.plan_normalizer import extract_phases_from_plan

        raw_phases = extract_phases_from_plan(plan.ai_raw_response or {})
        current = plan.current_phase_number or 1
        # Identical expression to /api/patient/plan, so the two screens can
        # never show the patient a different "of N".
        total = plan.total_phases or len(raw_phases) or 3
        name = next(
            (
                p.get("phase_name") or p.get("title")
                for p in raw_phases
                if p.get("phase_number") == current
            ),
            None,
        )
        stage = DiseaseStage(
            current=current,
            total=total,
            name=str(name) if name else None,
            day=_recovery_day(db, patient, plan),
        )

    # ---- WHAT HAPPENED TO ME + COMMON QUESTIONS ----------------------------
    explainer = _explainer_from_card(db, patient.id, lang)
    questions: List[DiseaseQuestion] = []
    matched_own_condition = explainer is not None

    try:
        entries = _fetch_education_entries(
            db, None, list(profile.condition_codes), profile.recovery_phase
        )
    except (SQLAlchemyError, NotImplementedError) as exc:
        # The registry being unreachable costs this screen its question list,
        # not the whole page — the stage band and the generated explainer are
        # sourced from different tables and are still true.
        try:
            db.rollback()
        except Exception:  # noqa: BLE001 — rollback is best-effort
            pass
        logger.warning(
            "my_disease_registry_unavailable",
            extra={"error_type": type(exc).__name__, "error": str(exc)[:200]},
        )
        entries = []

    for entry in entries:
        title, content = get_content_by_language(entry, lang)
        # An entry that names one of this patient's own ICD-10 codes is
        # personalized; one with an empty condition list is general material
        # that matched everybody.
        if getattr(entry, "conditions_icd10", None):
            matched_own_condition = True
        if explainer is None and entry.category == "condition" and content:
            explainer = DiseaseExplainer(
                title=title or "",
                summary=_summarise(content),
                read_minutes=_read_minutes(content),
                source="registry",
                education_id=entry.education_id,
            )
            continue
        if len(questions) < _MAX_QUESTIONS and title:
            questions.append(
                DiseaseQuestion(
                    education_id=entry.education_id,
                    question=title,
                    category=entry.category,
                )
            )
    # ---- WHY THIS APPLIES TO YOU -------------------------------------------
    diagnosis = None
    if profile.diagnoses:
        diagnosis = profile.diagnoses[0]
    elif plan is not None:
        diagnosis = safe_text(plan, "diagnosis", "") or None

    basis: List[str] = []
    if diagnosis:
        basis.append(_BASIS_DIAGNOSIS)
    if stage is not None:
        basis.append(_BASIS_STAGE)
        if stage.day is not None:
            basis.append(_BASIS_DAY)
    if profile.medications:
        basis.append(_BASIS_MEDICATIONS)

    return MyDiseaseResponse(
        explainer=explainer,
        stage=stage,
        questions=questions,
        personalization=DiseasePersonalization(
            is_personalized=matched_own_condition and bool(basis),
            diagnosis=diagnosis,
            basis=basis,
        ),
    )
