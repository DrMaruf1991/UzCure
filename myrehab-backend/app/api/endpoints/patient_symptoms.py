import logging

logger = logging.getLogger(__name__)
"""
Patient Symptoms API - Unified Endpoint
=======================================
Combines daily check-ins (pain, fatigue, swelling) and adverse events
into a single patient-facing API for the mobile app.

Endpoints:
  GET  /api/patient/symptoms       - Get symptom history
  POST /api/patient/symptoms       - Log new symptom
  GET  /api/patient/symptoms/today - Get today's symptom status
"""

from app.core.clinic_time import clinic_today
from datetime import datetime, timezone, date, timedelta
from typing import List, Optional, Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from pydantic import BaseModel, ConfigDict, Field

from app.db.database import get_db
from app.api.deps import require_role, get_current_clinic_id
from app.models.user import User
from app.models.patient import Patient
from app.models.daily_log import DailyLog, FlareType
from app.models.adverse_event import AdverseEvent
from app.core.messages import get_message, MessageKey

router = APIRouter(prefix="/patient", tags=["Patient Symptoms"])


# ============================================================================
# SCHEMAS
# ============================================================================


class SymptomLogCreate(BaseModel):
    """Schema for logging a new symptom."""

    symptom_type: str = Field(
        ..., min_length=1, max_length=100, description="Patient-reported symptom label"
    )
    severity: Literal["mild", "moderate", "severe"] = Field(
        ...,
        description="Severity: mild, moderate, severe",
    )
    location: Optional[str] = Field(None, description="Body location if applicable")
    description: Optional[str] = Field(None, max_length=500)
    pain_score: Optional[int] = Field(None, ge=0, le=10)


class SymptomLogOut(BaseModel):
    """Output schema for a symptom log entry."""

    id: int
    date: date
    symptom_type: str
    severity: str
    location: Optional[str] = None
    description: Optional[str] = None
    pain_score: Optional[int] = None
    source: str  # "checkin" or "adverse_event"
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class TodaySymptomStatus(BaseModel):
    """Today's symptom summary."""

    has_logged_today: bool
    pain_score: Optional[int] = None
    fatigue_level: Optional[str] = None
    has_swelling: bool = False
    flare_type: Optional[str] = None
    flare_reason: Optional[str] = None
    adverse_events_today: int = 0


class SymptomHistoryResponse(BaseModel):
    """Full symptom history response."""

    total: int
    symptoms: List[SymptomLogOut]


_SYMPTOM_TYPE_META_PREFIX = "[symptom_type:"
_SEVERITY_META_PREFIX = "[severity:"


def _to_utc_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _fallback_created_at(log_date: date, created_at: Optional[datetime]) -> datetime:
    if created_at is not None:
        return _to_utc_aware(created_at)
    return _to_utc_aware(datetime.combine(log_date, datetime.min.time()))


def _normalize_symptom_type(raw_symptom_type: str) -> str:
    value = raw_symptom_type.strip().lower()
    symptom_map = {
        "pain": "pain",
        "joint pain": "pain",
        "muscle pain": "pain",
        "bo'g'im og'liq": "pain",
        "bo'g'im og'riq": "pain",
        "bog'im og'liq": "pain",
        "bog'im og'riq": "pain",
        "bogim og'liq": "pain",
        "bogim og'riq": "pain",
        "og'riq": "pain",
        "ogriq": "pain",
        "fatigue": "fatigue",
        "charchoq": "fatigue",
        "swelling": "swelling",
        "shish": "swelling",
        "dizziness": "dizziness",
        "bosh aylanishi": "dizziness",
        "nausea": "nausea",
        "ko'ngil aynishi": "nausea",
        "kongil aynishi": "nausea",
        "other": "other",
    }
    return symptom_map.get(value, "other")


def _pack_description(
    raw_symptom_type: str, raw_severity: str, description: Optional[str]
) -> Optional[str]:
    clean_description = (description or "").strip()
    meta_lines = []
    if raw_symptom_type:
        meta_lines.append(f"{_SYMPTOM_TYPE_META_PREFIX}{raw_symptom_type}]")
    if raw_severity:
        meta_lines.append(f"{_SEVERITY_META_PREFIX}{raw_severity}]")
    if not meta_lines:
        return clean_description or None
    if clean_description:
        return "\n".join([*meta_lines, clean_description])
    return "\n".join(meta_lines)


def _unpack_description(
    description: Optional[str],
    fallback_symptom_type: str,
    fallback_severity: Optional[str] = None,
) -> tuple[str, Optional[str], Optional[str]]:
    if not description:
        return fallback_symptom_type, fallback_severity, None

    lines = description.splitlines()
    raw_symptom_type = fallback_symptom_type
    raw_severity = fallback_severity
    body_lines = []

    for line in lines:
        if line.startswith(_SYMPTOM_TYPE_META_PREFIX) and line.endswith("]"):
            raw_symptom_type = (
                line[len(_SYMPTOM_TYPE_META_PREFIX) : -1].strip() or fallback_symptom_type
            )
            continue
        if line.startswith(_SEVERITY_META_PREFIX) and line.endswith("]"):
            raw_severity = line[len(_SEVERITY_META_PREFIX) : -1].strip() or fallback_severity
            continue
        body_lines.append(line)

    clean_description = "\n".join(body_lines).strip() or None
    return raw_symptom_type, raw_severity, clean_description


def _build_symptom_severity(log: DailyLog) -> str:
    # A numeric pain value or legacy fatigue bucket is an observation, not a
    # diagnosis-independent clinical severity class. Explicit patient-reported
    # severity is preserved in the packed metadata and takes precedence in the
    # history builder; legacy rows without it must remain unassessed.
    return "not_assessed"


def _strip_legacy_labels(text: Optional[str]) -> Optional[str]:
    """Drop legacy 'Location: …' / 'Pain score: …' segments baked into older
    adverse-event descriptions. Location + pain are structured fields rendered
    separately by the client, so the body must hold only the patient's note —
    the English labels were leaking into the UI untranslated."""
    if not text:
        return text
    kept = [
        seg.strip()
        for seg in text.split("|")
        if not seg.strip().lower().startswith(("location:", "pain score:"))
    ]
    return " | ".join(s for s in kept if s).strip() or None


def _build_adverse_event_description(symptom: SymptomLogCreate) -> str:
    # Location + pain are stored as structured fields (symptoms[] / pain_score)
    # and rendered separately by the client, so the free-text body holds ONLY
    # the patient's note — never English "Location:"/"Pain score:" labels.
    base_description = (symptom.description or "").strip() or (
        f"{symptom.severity.title()} {symptom.symptom_type} reported"
    )
    return (
        _pack_description(symptom.symptom_type, symptom.severity, base_description)
        or base_description
    )


# ============================================================================
# HELPERS
# ============================================================================


def get_patient_from_user(db: Session, user: User, clinic_id: int) -> Patient:
    """Get patient record from user."""
    patient = (
        db.query(Patient).filter(Patient.user_id == user.id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))
    return patient


# ============================================================================
# ENDPOINTS
# ============================================================================


@router.get("/symptoms", response_model=SymptomHistoryResponse)
def get_symptom_history(
    days: int = Query(30, ge=1, le=365, description="Number of days to look back"),
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get patient's symptom history combining daily check-ins and adverse events.
    Returns unified list sorted by date descending.
    """
    patient = get_patient_from_user(db, current_user, clinic_id)
    since_date = clinic_today() - timedelta(days=days)

    symptoms = []

    # Get daily logs with symptoms
    daily_logs = (
        db.query(DailyLog)
        .filter(DailyLog.patient_id == patient.id, DailyLog.log_date >= since_date)
        .order_by(DailyLog.log_date.desc())
        .all()
    )

    for log in daily_logs:
        # Only include if there's symptom data (explicitly check for None, not falsy values)
        has_pain = log.pain_score is not None
        has_swelling = log.has_swelling is True
        has_fatigue = log.fatigue_level is not None and log.fatigue_level != ""

        if has_pain or has_swelling or has_fatigue:
            symptom_type = "pain" if has_pain else ("swelling" if has_swelling else "fatigue")
            severity = _build_symptom_severity(log)
            symptom_type, raw_severity, description = _unpack_description(
                log.pain_notes or log.notes,
                symptom_type,
                severity,
            )

            symptoms.append(
                SymptomLogOut(
                    id=log.id,
                    date=log.log_date,
                    symptom_type=symptom_type,
                    severity=raw_severity or severity,
                    location=log.pain_location or log.swelling_location,
                    description=description,
                    pain_score=log.pain_score,
                    source="checkin",
                    created_at=_fallback_created_at(log.log_date, log.created_at),
                )
            )

    # Get adverse events
    adverse_events = (
        db.query(AdverseEvent)
        .filter(
            AdverseEvent.patient_id == patient.id,
            AdverseEvent.reported_at
            >= datetime.combine(since_date, datetime.min.time()).replace(tzinfo=timezone.utc),
        )
        .order_by(AdverseEvent.reported_at.desc())
        .all()
    )

    for event in adverse_events:
        symptom_type, raw_severity, description = _unpack_description(
            event.description,
            event.event_type,
            event.severity,
        )
        symptoms.append(
            SymptomLogOut(
                id=event.id + 1000000,  # Offset to avoid ID collision
                date=(event.onset_date or event.reported_at).date()
                if (event.onset_date or event.reported_at)
                else clinic_today(),
                symptom_type=symptom_type,
                severity=raw_severity or event.severity,
                location=(event.symptoms or [None])[0]
                if isinstance(event.symptoms, list)
                else None,
                description=_strip_legacy_labels(description),
                pain_score=None,
                source="adverse_event",
                created_at=_fallback_created_at(
                    (
                        (event.onset_date or event.reported_at).date()
                        if (event.onset_date or event.reported_at)
                        else clinic_today()
                    ),
                    event.reported_at,
                ),
            )
        )

    # Sort by symptom date primary, created_at secondary (date is the real event date)
    symptoms.sort(key=lambda x: (x.date, x.created_at), reverse=True)

    return SymptomHistoryResponse(total=len(symptoms), symptoms=symptoms)


@router.post("/symptoms", response_model=SymptomLogOut, status_code=201)
def log_symptom(
    symptom: SymptomLogCreate,
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Log a new symptom. Creates or updates today's daily log.
    For severe symptoms, automatically creates an adverse event.
    """
    patient = get_patient_from_user(db, current_user, clinic_id)
    today = clinic_today()

    # Get or create today's log
    from app.services.daily_log_repo import get_or_create_daily_log

    log = get_or_create_daily_log(db, patient.id, today)

    normalized_symptom_type = _normalize_symptom_type(symptom.symptom_type)
    packed_description = _pack_description(
        symptom.symptom_type, symptom.severity, symptom.description
    )

    # Update based on symptom type
    if normalized_symptom_type == "pain":
        log.pain_score = symptom.pain_score
        log.pain_location = symptom.location
        log.pain_notes = packed_description
    elif normalized_symptom_type == "swelling":
        log.has_swelling = True
        log.swelling_location = symptom.location
        log.notes = packed_description
    elif normalized_symptom_type == "fatigue":
        fatigue_map = {"mild": "low", "moderate": "medium", "severe": "high"}
        log.fatigue_level = fatigue_map.get(symptom.severity, "medium")
        log.notes = packed_description

    if symptom.pain_score is not None and normalized_symptom_type != "pain":
        log.pain_score = symptom.pain_score
        if symptom.location and not log.pain_location:
            log.pain_location = symptom.location

    log.updated_at = datetime.now(timezone.utc)

    should_create_event = symptom.severity == "severe" or normalized_symptom_type in {
        "dizziness",
        "nausea",
        "other",
    }

    # For severe or non-DailyLog symptom types, also create adverse event
    if should_create_event:
        import secrets as _secrets

        event_code = f"AE-{datetime.now().year}-{_secrets.token_hex(4).upper()}"

        # onset_date should be date type, not datetime
        today = clinic_today()

        adverse = AdverseEvent(
            patient_id=patient.id,
            event_code=event_code,
            event_type=normalized_symptom_type,
            severity=symptom.severity,
            description=_build_adverse_event_description(symptom),
            symptoms=[symptom.location] if symptom.location else None,
            onset_date=datetime.combine(today, datetime.min.time()).replace(tzinfo=timezone.utc),
            reported_by_role="patient",
            status="reported",
        )
        db.add(adverse)

        if symptom.severity == "severe":
            # Classify as adverse flare
            log.flare_type = FlareType.ADVERSE.value
            log.flare_reason = f"Severe {symptom.symptom_type} reported"
            log.alert_triggered = True
            log.alert_type = "severe_symptom"

    db.commit()
    db.refresh(log)

    try:
        from app.services.care_team_notice import notify_care_team
        from app.services.notification_router import notify

        # Look up patient display name without triggering decryption errors;
        # template renders #ID when name is missing.
        try:
            from app.models.user import User

            u = db.query(User).filter(User.id == patient.user_id).first()
            patient_name = (
                (getattr(u, "full_name", None) or f"#{patient.id}") if u else f"#{patient.id}"
            )
        except Exception:
            patient_name = f"#{patient.id}"
        # EVENT EXISTS != NOTIFICATION REQUIRED.
        #
        # This fired on EVERY symptom log; severity merely toggled the label
        # between "high" and "normal". The rule targets the doctor at tier 2, so
        # a mild, routine, entirely expected symptom became a queue entry a
        # clinician has to dismiss. The spec's rule is the opposite: routine
        # reports persist and trend silently, and only meaningful deterioration
        # reaches a doctor.
        #
        # The gate reuses `should_create_event` -- this file's OWN existing
        # definition of a clinically significant report (severe, or a symptom
        # type outside the routine daily-log set). A second, different threshold
        # invented here would leave the file with two competing notions of
        # significance, and a hardcoded clinical rule of my own is precisely
        # what the registry-only mandate forbids.
        #
        # The log, the daily-log sync and the adverse event are all unchanged.
        # Only the doctor-facing ping is gated.
        # THE ADVERSE-EVENT THRESHOLD IS NOT THE NOTIFICATION THRESHOLD.
        #
        # This gate reused `should_create_event` (severe, or a type that has no
        # DailyLog home). Because `_normalize_symptom_type` maps anything
        # unrecognised to "other", the only types it actually silenced were the
        # three it knows -- pain, fatigue and swelling -- at mild AND MODERATE.
        #
        # Moderate swelling is how a post-operative DVT presents. Moderate pain
        # with a pain score of 10 was silent too, because the score played no
        # part in the decision at all. Nothing else compensated: the only other
        # notify in this file is severe-only.
        #
        # What is genuinely routine is MILD. The doctor-facing ping now fires
        # from moderate upward, or on a high self-reported pain score. This is
        # the patient's OWN severity selection and their own 0-10 score, not a
        # diagnosis dictionary -- the registry-only mandate is about inventing
        # clinical rules, and reading back what the patient told us is not that.
        # S9 (P2/P6): the fixed `pain_score >= 7` cut-off is gone. A reported pain
        # score is judged the way the daily check-in judges it (SafetyMonitor):
        # against THIS patient's plan stop threshold, and a score with no recorded
        # threshold is unjudgeable and goes to the doctor (fail closed), never
        # silently "routine". The patient's own severity selection still decides
        # the rest: moderate and severe reach the doctor, mild without a pain
        # score trends on the record.
        pain_score_judgement = None
        if symptom.pain_score is not None:
            from app.services.safety_monitor import SafetyMonitor

            pain_score_judgement = SafetyMonitor(db).check_exercise_safety(
                patient_id=patient.id,
                pain_level=symptom.pain_score,
                fatigue_level=None,
                exercise_type="symptom_report",
            )
        _notify_doctor = (
            should_create_event
            or symptom.severity == "moderate"
            or bool(pain_score_judgement and pain_score_judgement.get("escalate"))
        )
        care_team = None
        if _notify_doctor:
            care_team = notify_care_team(
                db,
                "symptom_submitted",
                patient_id=patient.id,
                template_key="symptom_submitted",
                template_params={
                    # Bundling key -- see the note in patient_vitals.py. Without
                    # it this stream cannot be grouped by patient at all.
                    "patient_id": patient.id,
                    "patient_name": patient_name,
                    "severity": symptom.severity,
                    "symptom_type": normalized_symptom_type,
                    "pain_score": symptom.pain_score if symptom.pain_score is not None else "—",
                },
                severity="high" if symptom.severity == "severe" else "normal",
                reference_type="daily_log",
                reference_id=log.id,
            )
        # Patient-side acknowledgement for a severe symptom. It states only what
        # the care-team notice above actually did (care_team_notice: delivered,
        # in the inbox, failed or unconfirmed) -- never "your doctor was
        # notified" for a notice that was not sent.
        if symptom.severity == "severe" and care_team is not None:
            notify(
                db,
                "severe_symptom_alert",
                patient_id=patient.id,
                template_key=care_team.template_key,
                template_params={},
                severity="high",
                reference_type="daily_log",
                reference_id=log.id,
            )
    except Exception:
        # A dropped clinician notification must leave a trace. The request still succeeds -- failing the user's action because a notification could not be sent would be worse -- but the failure is no longer invisible.
        logger.exception("notification dispatch failed")

    return SymptomLogOut(
        id=log.id,
        date=log.log_date,
        symptom_type=symptom.symptom_type,
        severity=symptom.severity,
        location=symptom.location,
        description=symptom.description,
        pain_score=symptom.pain_score,
        source="checkin",
        created_at=_fallback_created_at(log.log_date, log.created_at),
    )


@router.get("/symptoms/today", response_model=TodaySymptomStatus)
def get_today_symptoms(
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get today's symptom status summary.
    """
    patient = get_patient_from_user(db, current_user, clinic_id)
    today = clinic_today()

    # Get today's log
    log = (
        db.query(DailyLog)
        .filter(DailyLog.patient_id == patient.id, DailyLog.log_date == today)
        .first()
    )

    # Count today's adverse events
    today_start = datetime.combine(today, datetime.min.time()).replace(tzinfo=timezone.utc)
    adverse_count = (
        db.query(AdverseEvent)
        .filter(AdverseEvent.patient_id == patient.id, AdverseEvent.reported_at >= today_start)
        .count()
    )

    if not log:
        return TodaySymptomStatus(has_logged_today=False, adverse_events_today=adverse_count)

    return TodaySymptomStatus(
        has_logged_today=True,
        pain_score=log.pain_score,
        fatigue_level=log.fatigue_level,
        has_swelling=log.has_swelling or False,
        flare_type=log.flare_type,
        flare_reason=log.flare_reason,
        adverse_events_today=adverse_count,
    )
