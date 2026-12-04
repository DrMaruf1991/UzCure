from __future__ import annotations
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_clinic_id,
    get_user_id_as_int,
    require_role,
    require_verified_doctor,
)
from app.db.database import get_db
from app.models.doctor import Doctor
from app.models.user import User
from app.services.content_identity import dedupe_by, event_identity
from app.services.myhub_scope import (
    SpecialtyScope,
    first_in_scope,
    iter_in_scope,
    normalise_specialty_tags,
    require_specialty_scope,
    specialty_scope,
)

router = APIRouter(prefix="/doctor/education")


# ─── Schemas ──────────────────────────────────────────────────────────────────


class ClinicalCaseResponse(BaseModel):
    id: int
    case_type: str
    title: str
    # Translations (v1054). Serving the whole set rather than resolving
    # server-side keeps this consistent with the journal feed, which the client
    # already localises, and lets a doctor switch language without a refetch.
    # Absent values are None and the client falls back to English.
    title_uz: Optional[str] = None
    title_ru: Optional[str] = None
    specialty: Optional[str] = None
    difficulty: Optional[str] = None
    content: dict
    content_uz: Optional[dict] = None
    content_ru: Optional[dict] = None
    week_label: Optional[str] = None
    # The case's real source, promoted from `content` so every MyHub item shows
    # it the same way (ADD-SPEC-004). None when the stored case names none.
    references: Optional[List[str]] = None
    evidence_source: Optional[str] = None
    is_completed: bool = False
    is_correct: Optional[bool] = None
    model_config = ConfigDict(from_attributes=True)


class CompleteAnswerRequest(BaseModel):
    selected_answer: Optional[str] = None


class CompleteCaseResponse(BaseModel):
    case_id: int
    is_correct: Optional[bool] = None
    completed_at: str


class CMEEventResponse(BaseModel):
    id: int
    name: str
    name_uz: Optional[str] = None
    name_ru: Optional[str] = None
    organizer: Optional[str] = None
    event_type: str
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    location_city: Optional[str] = None
    location_country: Optional[str] = None
    is_virtual: Optional[bool] = False
    cpd_credits: Optional[float] = None
    registration_url: Optional[str] = None
    abstract_deadline: Optional[date] = None
    registration_deadline: Optional[date] = None
    funding_amount: Optional[str] = None
    eligibility_notes: Optional[str] = None
    description: Optional[str] = None
    description_uz: Optional[str] = None
    description_ru: Optional[str] = None
    specialties: Optional[list] = None
    status: Optional[str] = "upcoming"
    model_config = ConfigDict(from_attributes=True)


class CMEDigestResponse(BaseModel):
    events: List[CMEEventResponse]
    fellowships: List[CMEEventResponse]
    total_events: int
    total_fellowships: int


# ─── Helpers ──────────────────────────────────────────────────────────────────


def _get_doctor(db: Session, user: User) -> Optional[Doctor]:
    return db.query(Doctor).filter(Doctor.user_id == int(user.id)).first()


def _require_scope(db: Session, user: User) -> SpecialtyScope:
    """MyHub scope (app/services/myhub_scope.py): 404 no profile, 409 verified_specialty_required."""
    return require_specialty_scope(db, int(user.id))


def _case_references(content) -> Optional[List[str]]:
    refs = content.get("references") if isinstance(content, dict) else None
    if isinstance(refs, str):
        refs = [refs]
    if not isinstance(refs, list):
        return None
    cleaned = [r.strip() for r in refs if isinstance(r, str) and r.strip()]
    return cleaned or None


def _case_evidence_source(content) -> Optional[str]:
    value = content.get("evidence_source") if isinstance(content, dict) else None
    return value.strip() if isinstance(value, str) and value.strip() else None


# ─── Clinical Cases ───────────────────────────────────────────────────────────


@router.get("/clinical-cases", response_model=List[ClinicalCaseResponse])
def list_clinical_cases(
    case_type: Optional[str] = Query(
        None, description="case_of_week | diagnostic_puzzle | dilemma"
    ),
    limit: int = Query(10, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("doctor")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """List cases anchored to the doctor's verified specialty profile."""
    try:
        from app.models.doctor_clinical_case import DoctorClinicalCase, DoctorClinicalCaseCompletion

        scope = _require_scope(db, current_user)
        doctor_id = scope.doctor.id

        q = db.query(DoctorClinicalCase).filter(DoctorClinicalCase.is_active == True)
        if case_type:
            q = q.filter(DoctorClinicalCase.case_type == case_type)
        q = q.order_by(DoctorClinicalCase.created_at.desc(), DoctorClinicalCase.id.desc())
        cases = first_in_scope(q, lambda case: case.specialty, scope, limit)

        completed_ids: set = set()
        correct_map: dict = {}
        if doctor_id and cases:
            case_ids = [c.id for c in cases]
            completions = (
                db.query(DoctorClinicalCaseCompletion)
                .filter(
                    DoctorClinicalCaseCompletion.doctor_id == doctor_id,
                    DoctorClinicalCaseCompletion.case_id.in_(case_ids),
                )
                .all()
            )
            for comp in completions:
                completed_ids.add(comp.case_id)
                correct_map[comp.case_id] = comp.is_correct

        result = []
        for case in cases:
            result.append(
                # Field-by-field, NOT model_validate(case), because
                # is_completed / is_correct are computed per requesting doctor
                # and are not columns.
                #
                # That is also how the v1054 translations went missing: the
                # column was added, the migration ran, the backfill wrote real
                # Uzbek and Russian titles, the schema declared the fields —
                # and this constructor never passed them, so the API returned
                # null and every card rendered English. Nothing failed; the
                # value was simply dropped one step before the wire.
                #
                # Any new column on DoctorClinicalCase must be added HERE too.
                # `test_clinical_case_response_serves_every_translated_column`
                # fails if it is not.
                ClinicalCaseResponse(
                    id=case.id,
                    case_type=case.case_type,
                    title=case.title,
                    title_uz=case.title_uz,
                    title_ru=case.title_ru,
                    specialty=case.specialty,
                    difficulty=case.difficulty,
                    content=case.content or {},
                    content_uz=case.content_uz,
                    content_ru=case.content_ru,
                    week_label=case.week_label,
                    references=_case_references(case.content),
                    evidence_source=_case_evidence_source(case.content),
                    is_completed=case.id in completed_ids,
                    is_correct=correct_map.get(case.id),
                )
            )
        return result
    except SQLAlchemyError:
        raise HTTPException(
            status_code=503, detail="Doctor education extra tables not migrated yet"
        )


@router.post("/clinical-cases/{case_id}/complete", response_model=CompleteCaseResponse)
def complete_clinical_case(
    case_id: int,
    payload: CompleteAnswerRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("doctor")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Mark a clinical case as completed, optionally with a selected answer."""
    from datetime import datetime, timezone

    try:
        from app.models.doctor_clinical_case import DoctorClinicalCase, DoctorClinicalCaseCompletion

        scope = _require_scope(db, current_user)
        doctor = scope.doctor

        case = db.query(DoctorClinicalCase).filter(DoctorClinicalCase.id == case_id).first()
        if not case or not scope.matches(case.specialty):
            raise HTTPException(status_code=404, detail="Case not found")

        existing = (
            db.query(DoctorClinicalCaseCompletion)
            .filter(
                DoctorClinicalCaseCompletion.doctor_id == doctor.id,
                DoctorClinicalCaseCompletion.case_id == case_id,
            )
            .first()
        )

        is_correct: Optional[bool] = None
        if payload.selected_answer:
            correct_answer = (case.content or {}).get("correct_answer")
            if correct_answer:
                is_correct = payload.selected_answer.upper() == correct_answer.upper()

        if existing:
            existing.selected_answer = payload.selected_answer
            existing.is_correct = is_correct
            db.commit()
            return CompleteCaseResponse(
                case_id=case_id,
                is_correct=is_correct,
                completed_at=existing.completed_at.isoformat() if existing.completed_at else "",
            )

        now = datetime.now(timezone.utc)
        completion = DoctorClinicalCaseCompletion(
            doctor_id=doctor.id,
            case_id=case_id,
            selected_answer=payload.selected_answer,
            is_correct=is_correct,
        )
        db.add(completion)
        db.commit()
        return CompleteCaseResponse(
            case_id=case_id, is_correct=is_correct, completed_at=now.isoformat()
        )
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Clinical case tables not migrated yet")


# ─── CME Events ───────────────────────────────────────────────────────────────


class CMEEventIn(BaseModel):
    """A CME event or conference submitted by a doctor."""

    name: str
    event_type: str = "conference"
    organizer: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    location_city: Optional[str] = None
    location_country: Optional[str] = None
    is_virtual: Optional[bool] = False
    cpd_credits: Optional[float] = None
    registration_url: Optional[str] = None
    registration_deadline: Optional[date] = None
    abstract_deadline: Optional[date] = None
    description: Optional[str] = None
    name_ru: Optional[str] = None
    name_uz: Optional[str] = None
    description_ru: Optional[str] = None
    description_uz: Optional[str] = None
    # ANY specialty or subspecialty on earth. Not a fixed list.
    specialties: Optional[List[str]] = None


_FUNDING_TYPES = ("fellowship", "grant")


def _scoped_events(query, scope: SpecialtyScope, limit: int) -> list:
    """Events in scope, soonest first, one row per congress.

    The same congress can be recorded more than once (production holds
    "ESC Congress 2026" twice, as ids 1 and 2), so identity dedupe runs over the
    scoped rows until ``limit`` distinct events are collected.
    """
    from app.models.cme_event import CMEEvent

    ordered = query.order_by(CMEEvent.start_date.asc(), CMEEvent.id.asc())
    kept: list = []
    for event in iter_in_scope(ordered, lambda row: row.specialties, scope):
        kept = dedupe_by([*kept, event], event_identity)
        if len(kept) >= limit:
            break
    return kept


# Event types the reader and the digest already understand. A free-text type
# would render as a raw string on the card and never match a filter.
CME_EVENT_TYPES = ("conference", "webinar", "workshop", "fellowship", "grant")


def normalise_cme_specialties(raw) -> List[str]:
    """Clean a submitted specialty list, keeping BOTH the submitter's words and the resolved key.

    A submitter may type any subspecialty ("paediatric interventional cardiology",
    "neuroradiology") and it is stored as typed PLUS its parent ("cardiology",
    "radiology"), so the event is findable at either level. Placeholders are dropped.
    Shared with the admin CME CRUD (app/services/myhub_scope.py).
    """
    return normalise_specialty_tags(raw)


def _submitter_specialty(db: Session, user: User) -> Optional[str]:
    doctor = _get_doctor(db, user)
    return doctor.specialty if specialty_scope(doctor) is not None else None


@router.post("/cme/events", response_model=CMEEventResponse, status_code=201)
def create_cme_event(
    data: CMEEventIn,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
):
    """A doctor submits a CME event or conference.

    Gated on a VERIFIED doctor — unlike declaring your own profession, this
    writes content every other doctor in the platform will read, so it is a
    privilege verification grants rather than an input to it.

    `specialties` accepts any specialty or subspecialty and stores it
    alongside its resolved parent, so an event tagged "electrophysiology"
    surfaces for cardiologists too.
    """
    from app.models.cme_event import CMEEvent

    name = (data.name or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="name is required")

    event_type = (data.event_type or "conference").strip().lower()
    if event_type not in CME_EVENT_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"event_type must be one of {', '.join(CME_EVENT_TYPES)}",
        )

    if data.start_date and data.end_date and data.end_date < data.start_date:
        raise HTTPException(status_code=422, detail="end_date cannot precede start_date")

    if data.cpd_credits is not None and (data.cpd_credits < 0 or data.cpd_credits > 200):
        raise HTTPException(status_code=422, detail="cpd_credits must be between 0 and 200")

    url = (data.registration_url or "").strip()
    if url and not url.lower().startswith(("http://", "https://")):
        # A bare "example.com" renders as a relative link and navigates the
        # doctor inside the app instead of out to the organiser.
        raise HTTPException(status_code=422, detail="registration_url must start with http(s)://")

    event = CMEEvent(
        name=name,
        name_ru=(data.name_ru or None),
        name_uz=(data.name_uz or None),
        organizer=(data.organizer or None),
        event_type=event_type,
        start_date=data.start_date,
        end_date=data.end_date,
        location_city=(data.location_city or None),
        location_country=(data.location_country or None),
        is_virtual=bool(data.is_virtual),
        cpd_credits=data.cpd_credits,
        registration_url=(url or None),
        registration_deadline=data.registration_deadline,
        abstract_deadline=data.abstract_deadline,
        description=(data.description or None),
        description_ru=(data.description_ru or None),
        description_uz=(data.description_uz or None),
        # An event submitted without specialties used to be stored as [] and shown to
        # nobody; it belongs to the submitting doctor's own verified specialty.
        specialties=normalise_cme_specialties(data.specialties)
        or normalise_cme_specialties([_submitter_specialty(db, current_user)]),
        status="upcoming",
        is_active=True,
        created_by_user_id=get_user_id_as_int(current_user),
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


@router.get("/cme/events", response_model=List[CMEEventResponse])
def list_cme_events(
    event_type: Optional[str] = Query(None, description="conference | webinar | workshop"),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("doctor")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """List upcoming events anchored to the doctor's verified specialty."""
    try:
        from app.models.cme_event import CMEEvent

        scope = _require_scope(db, current_user)
        q = db.query(CMEEvent).filter(
            CMEEvent.is_active == True,
            CMEEvent.event_type.notin_(_FUNDING_TYPES),
        )
        if event_type:
            q = q.filter(CMEEvent.event_type == event_type)
        return _scoped_events(q, scope, limit)
    except SQLAlchemyError:
        raise HTTPException(
            status_code=503, detail="Doctor education extra tables not migrated yet"
        )


@router.get("/cme/fellowships", response_model=List[CMEEventResponse])
def list_fellowships(
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("doctor")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """List fellowships and grants anchored to the doctor's verified specialty."""
    try:
        from app.models.cme_event import CMEEvent

        scope = _require_scope(db, current_user)
        q = db.query(CMEEvent).filter(
            CMEEvent.is_active == True,
            CMEEvent.event_type.in_(_FUNDING_TYPES),
        )
        return _scoped_events(q, scope, limit)
    except SQLAlchemyError:
        raise HTTPException(
            status_code=503, detail="Doctor education extra tables not migrated yet"
        )


@router.get("/cme/digest", response_model=CMEDigestResponse)
def get_cme_digest(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("doctor")),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Weekly CME digest: upcoming events + open fellowships in the doctor's specialty."""
    try:
        from app.models.cme_event import CMEEvent

        scope = _require_scope(db, current_user)
        active = db.query(CMEEvent).filter(CMEEvent.is_active == True)
        events = _scoped_events(
            active.filter(CMEEvent.event_type.notin_(_FUNDING_TYPES)), scope, 10
        )
        fellowships = _scoped_events(
            active.filter(CMEEvent.event_type.in_(_FUNDING_TYPES)), scope, 10
        )
        return CMEDigestResponse(
            events=events,
            fellowships=fellowships,
            total_events=len(events),
            total_fellowships=len(fellowships),
        )
    except SQLAlchemyError:
        raise HTTPException(
            status_code=503, detail="Doctor education extra tables not migrated yet"
        )
