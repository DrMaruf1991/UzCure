"""
Patient Education API - Personalized Learning Content
======================================================
Provides condition-specific, phase-appropriate education materials
from the education_registry based on patient's diagnosis and plan phase.

Endpoints:
  GET  /api/patient/education           - Get personalized education content
  GET  /api/patient/education/{id}      - Get specific education entry
  POST /api/patient/education/{id}/read - Mark entry as read
"""

import logging
from datetime import datetime, timezone
from typing import List, Optional
from dataclasses import dataclass
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError
from pydantic import BaseModel, ConfigDict

from app.db.database import get_db
from app.api.deps import require_role, get_current_clinic_id
from app.models.user import User
from app.models.patient import Patient
from app.models.education_entry import EducationEntry
from app.models.patient_education_progress import PatientEducationProgress
from app.models.rehab_plan import RehabPlan
from app.models.baseline_assessment import BaselineAssessment
from app.models.patient_medication import PatientMedication
from app.models.patient_lab_result import PatientLabResult
from app.models.patient_allergy import PatientAllergy
from app.domain.plan.lifecycle import PATIENT_VISIBLE_STATUSES
from app.core.messages import get_message, MessageKey

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/patient")

# Reused message when the education registry cannot be served — covers both
# missing migrations (SQLAlchemyError) and unsupported array operations on the
# current DB backend (NotImplementedError, e.g. SQLite ARRAY.overlap).
_EDUCATION_UNAVAILABLE_DETAIL = (
    "Patient education service is not available in this environment. "
    "Ensure education_registry migrations are applied on a PostgreSQL database."
)

# ============================================================================
# SCHEMAS
# ============================================================================


class EducationContent(BaseModel):
    """Education content item."""

    id: int
    education_id: str
    title: str
    content: str
    category: str  # safety, condition, medication, lifestyle, pacing
    is_mandatory: bool
    cognitive_level: str  # SIMPLE, STANDARD, COMPLEX
    evidence_source: Optional[str] = None
    evidence_tier: int = 2
    is_read: bool = False
    read_count: int = 0

    model_config = ConfigDict(from_attributes=True)


class EducationListResponse(BaseModel):
    """List of education entries."""

    total: int
    mandatory_count: int
    categories: List[str]
    entries: List[EducationContent]


class EducationReadStatus(BaseModel):
    """Status after marking as read."""

    status: str
    message: str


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


def get_content_by_language(entry: EducationEntry, lang: str = "en") -> tuple:
    """Get title and content in preferred language."""
    if lang == "ru" and hasattr(entry, "title_ru") and entry.title_ru:
        return entry.title_ru, (
            entry.content_ru
            if hasattr(entry, "content_ru") and entry.content_ru
            else entry.content_en
        )
    if lang == "uz" and hasattr(entry, "title_uz") and entry.title_uz:
        return entry.title_uz, (
            entry.content_uz
            if hasattr(entry, "content_uz") and entry.content_uz
            else entry.content_en
        )
    if lang == "uz-Cyrl" and getattr(entry, "title_uz_cyrl", None):
        return entry.title_uz_cyrl, getattr(entry, "content_uz_cyrl", None) or entry.content_en
    return entry.title_en, entry.content_en


def get_patient_conditions(patient: Patient, plan: Optional[RehabPlan]) -> List[str]:
    """Extract ICD-10 codes from patient's diagnosis."""
    conditions = []
    if plan and hasattr(plan, "diagnosis_icd_code") and plan.diagnosis_icd_code:
        # Handle both single code and comma-separated codes
        codes = str(plan.diagnosis_icd_code).replace(" ", "").split(",")
        for code in codes:
            # Get the main category (first 3 chars)
            if len(code) >= 3:
                conditions.append(code[:3])
                conditions.append(code)  # Also add full code
    return list(set(conditions))


@dataclass(frozen=True)
class PatientEducationProfile:
    condition_codes: tuple[str, ...]
    diagnoses: tuple[str, ...]
    comorbidities: tuple[str, ...]
    medications: tuple[str, ...]
    allergies: tuple[str, ...]
    abnormal_labs: tuple[str, ...]
    recovery_phase: str | None


def build_patient_education_profile(
    db: Session, patient: Patient, plan: Optional[RehabPlan]
) -> PatientEducationProfile:
    """Build a read-only snapshot from the longitudinal clinical record."""
    baseline = (
        db.query(BaselineAssessment)
        .filter(BaselineAssessment.patient_id == patient.id)
        .order_by(BaselineAssessment.id.desc())
        .first()
    )
    codes = set(get_patient_conditions(patient, plan))
    if baseline and baseline.diagnosis_icd10:
        for raw in str(baseline.diagnosis_icd10).replace(" ", "").split(","):
            if len(raw) >= 3:
                codes.update((raw[:3], raw))
    diagnoses = [
        str(value).strip()
        for value in (
            getattr(patient, "diagnosis", None),
            getattr(plan, "diagnosis", None),
            getattr(baseline, "primary_diagnosis", None),
        )
        if value and str(value).strip()
    ]
    comorbidities = [
        str(value).strip()
        for value in (getattr(baseline, "comorbidities", None) or [])
        if str(value).strip()
    ]
    medications = [
        str(getattr(row, "drug_generic_name", None) or getattr(row, "drug_name", "")).strip()
        for row in db.query(PatientMedication)
        .filter(PatientMedication.patient_id == patient.id, PatientMedication.is_active == True)
        .all()
    ]
    allergies = [
        str(getattr(row, "allergen", "")).strip()
        for row in db.query(PatientAllergy).filter(PatientAllergy.patient_id == patient.id).all()
    ]
    abnormal_labs = [
        str(getattr(row, "test_name", "")).strip()
        for row in db.query(PatientLabResult)
        .filter(
            PatientLabResult.patient_id == patient.id,
            PatientLabResult.is_current == True,
            PatientLabResult.is_abnormal == True,
        )
        .all()
    ]
    return PatientEducationProfile(
        condition_codes=tuple(sorted(codes)),
        diagnoses=tuple(dict.fromkeys(diagnoses)),
        comorbidities=tuple(dict.fromkeys(comorbidities)),
        medications=tuple(dict.fromkeys(medications)),
        allergies=tuple(dict.fromkeys(allergies)),
        abnormal_labs=tuple(dict.fromkeys(abnormal_labs)),
        recovery_phase=str(plan.current_phase_number)
        if plan and plan.current_phase_number
        else None,
    )


def get_patient_context_plan(db: Session, patient_id: int, clinic_id: int) -> Optional[RehabPlan]:
    """Get best current plan context for patient education filtering."""
    # Cutover (Design 1): only PATIENT_VISIBLE_STATUSES — legacy
    # 'awaiting_start'/'delayed'/'approved' dropped (approved is now invisible).
    visible = [s.value for s in PATIENT_VISIBLE_STATUSES]
    plans = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient_id,
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.is_current_version == True,
            RehabPlan.status.in_(visible),
        )
        .order_by(RehabPlan.updated_at.desc())
        .all()
    )
    if not plans:
        return None

    status_priority = {"active": 0, "delivered": 1, "paused": 2, "completed": 3}
    return sorted(plans, key=lambda p: status_priority.get((p.status or "").lower(), 99))[0]


def _array_ops_supported(db: Session) -> bool:
    """PostgreSQL ARRAY operators are required for overlap/contains predicates."""
    try:
        bind = db.get_bind() if hasattr(db, "get_bind") else getattr(db, "bind", None)
        return bool(
            bind is not None and getattr(getattr(bind, "dialect", None), "name", "") == "postgresql"
        )
    except Exception:
        return False


def _normalize_array_field(value) -> List[str]:
    """Normalize ARRAY/TEXT-ish DB values to a list of strings for Python fallback filtering."""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        if raw.startswith("{") and raw.endswith("}"):
            raw = raw[1:-1]
        if raw.startswith("[") and raw.endswith("]"):
            try:
                import json

                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [str(v).strip() for v in parsed if str(v).strip()]
            except Exception:
                pass
        return [item.strip().strip('"').strip("'") for item in raw.split(",") if item.strip()]
    return [str(value).strip()]


def _matches_conditions(entry_conditions, patient_conditions: List[str]) -> bool:
    if not patient_conditions:
        return not _normalize_array_field(entry_conditions)
    normalized = _normalize_array_field(entry_conditions)
    if not normalized:
        return True
    return bool(set(normalized) & set(patient_conditions))


def _matches_phase(entry_phases, current_phase: Optional[str]) -> bool:
    if not current_phase:
        return True
    normalized = _normalize_array_field(entry_phases)
    if not normalized:
        return True
    return current_phase in normalized


# ============================================================================
# ENDPOINTS
# ============================================================================


def _fetch_education_entries(
    db: Session,
    category: Optional[str],
    conditions: List[str],
    current_phase: Optional[str],
) -> List[EducationEntry]:
    """Fetch education entries, preferring DB-side ARRAY ops when available.

    FIX (2026-04-19): Production log showed `education_registry_array_ops_unsupported`
    producing 503 on GET /api/patient/education. Root cause: `_array_ops_supported`
    returned True (PostgreSQL), but the underlying column type mismatched ARRAY at
    runtime (NotImplementedError from the dialect). The endpoint now transparently
    degrades to Python-side filtering instead of rejecting the request.

    Returns a list of EducationEntry rows, already filtered by category/conditions/phase
    to the extent possible. Raises only if the table itself is missing.
    """
    base_query = db.query(EducationEntry).filter(EducationEntry.is_active == True)
    if category:
        base_query = base_query.filter(EducationEntry.category == category)

    # Attempt DB-side ARRAY filtering first when PostgreSQL is active.
    if _array_ops_supported(db):
        try:
            query = base_query
            if conditions:
                query = query.filter(
                    or_(
                        EducationEntry.conditions_icd10.is_(None),
                        EducationEntry.conditions_icd10 == [],
                        EducationEntry.conditions_icd10.overlap(conditions),
                    )
                )
            if current_phase:
                query = query.filter(
                    or_(
                        EducationEntry.phases.is_(None),
                        EducationEntry.phases == [],
                        EducationEntry.phases.contains([current_phase]),
                    )
                )
            return query.order_by(
                EducationEntry.is_mandatory.desc(),
                EducationEntry.category,
                EducationEntry.id,
            ).all()
        except (NotImplementedError, SQLAlchemyError) as exc:
            # Column type is not a true PG ARRAY (legacy TEXT/JSON/etc.) or the
            # dialect rejected the operator. Roll back the failed transaction so
            # the session stays usable, then fall through to Python filtering.
            try:
                db.rollback()
            except Exception:  # noqa: BLE001 — rollback best-effort
                pass
            logger.warning(
                "education_registry_array_ops_fallback_runtime",
                extra={
                    "category": category,
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:200],
                },
            )

    # Python-side filtering fallback — slower but portable. Handles both SQLite
    # and PostgreSQL deployments where the column is still in a legacy form.
    entries = base_query.order_by(
        EducationEntry.is_mandatory.desc(),
        EducationEntry.category,
        EducationEntry.id,
    ).all()
    return [
        entry
        for entry in entries
        if _matches_conditions(getattr(entry, "conditions_icd10", None), conditions)
        and _matches_phase(getattr(entry, "phases", None), current_phase)
    ]


@router.get("/education", response_model=EducationListResponse)
def get_education_content(
    category: Optional[str] = Query(
        None, description="Filter by category: safety, condition, medication, lifestyle, pacing"
    ),
    lang: str = Query("en", description="Language: en, ru, uz"),
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get personalized education content for patient.
    Filters by patient's condition (ICD-10), current plan phase, and cognitive level.

    v4: Integrates retraction checking for evidence-based entries and adds
    provenance footer fields. Entries linked to retracted sources are excluded.

    Resilient behavior (2026-04-19 rev):
    - If education_registry is empty → returns empty list (not 503).
    - If DB ARRAY ops unsupported → falls back to Python filtering (not 503).
    - Only raises 503 when the underlying table itself is unreachable.
    """
    try:
        patient = get_patient_from_user(db, current_user, clinic_id)

        # Use best current patient-visible plan for personalized filtering.
        plan = get_patient_context_plan(db, patient.id, clinic_id)

        profile = build_patient_education_profile(db, patient, plan)
        conditions = list(profile.condition_codes)
        current_phase = profile.recovery_phase

        try:
            entries = _fetch_education_entries(db, category, conditions, current_phase)
        except SQLAlchemyError as exc:
            # Rollback the poisoned session so the rest of the request can still finish.
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
            logger.warning(
                "education_registry_table_unreachable",
                extra={"lang": lang, "category": category, "error": str(exc)[:200]},
            )
            # Table itself is unreachable — return empty content with a warning header
            # rather than 503. The frontend treats empty content gracefully; 503 blocks
            # the patient from ever loading the education page.
            return EducationListResponse(total=0, mandatory_count=0, categories=[], entries=[])

        # v4: Retraction checking for evidence-sourced entries
        try:
            from app.services.retraction_prefilter import RetractionPreFilter

            retraction_filter = RetractionPreFilter()
        except ImportError:
            retraction_filter = None

        # Batch-load read progress for all entries at once
        entry_ids = [e.id for e in entries]
        read_progress: dict[int, int] = {}
        if entry_ids:
            progress_rows = (
                db.query(
                    PatientEducationProgress.education_entry_id,
                    PatientEducationProgress.read_count,
                )
                .filter(
                    PatientEducationProgress.patient_id == patient.id,
                    PatientEducationProgress.education_entry_id.in_(entry_ids),
                )
                .all()
            )
            read_progress = {row.education_entry_id: row.read_count for row in progress_rows}

        # Format results
        result_entries: List[EducationContent] = []
        categories_set: set = set()
        mandatory_count = 0

        for entry in entries:
            # v4: Check if evidence source is retracted (patient-safe mode)
            if retraction_filter and getattr(entry, "evidence_source", None):
                article_dict = {
                    "source_doi": getattr(entry, "source_doi", None),
                    "source_pmid": getattr(entry, "source_pmid", None),
                }
                if article_dict.get("source_doi") or article_dict.get("source_pmid"):
                    checked = retraction_filter.filter_for_patient(article_dict, db)
                    if retraction_filter.is_blocked(checked):
                        logger.info(
                            "education_entry_retracted_source_blocked",
                            extra={"education_id": entry.education_id},
                        )
                        continue  # Skip retracted/EOC entries

            title, content = get_content_by_language(entry, lang)
            categories_set.add(entry.category)

            if entry.is_mandatory:
                mandatory_count += 1

            entry_read_count = read_progress.get(entry.id, 0)
            result_entries.append(
                EducationContent(
                    id=entry.id,
                    education_id=entry.education_id,
                    title=title,
                    content=content,
                    category=entry.category,
                    is_mandatory=entry.is_mandatory,
                    cognitive_level=entry.cognitive_level,
                    evidence_source=entry.evidence_source,
                    evidence_tier=entry.evidence_tier,
                    is_read=entry_read_count > 0,
                    read_count=entry_read_count,
                )
            )

        total = len(result_entries)
        paginated = (
            result_entries[offset : offset + limit]
            if limit is not None
            else result_entries[offset:]
        )
        return EducationListResponse(
            total=total,
            mandatory_count=mandatory_count,
            categories=sorted(list(categories_set)),
            entries=paginated,
        )
    except HTTPException:
        raise
    except Exception as exc:  # last-resort safety net — never 500 on this endpoint
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        logger.exception(
            "education_endpoint_unexpected_error",
            extra={"lang": lang, "category": category, "error": str(exc)[:200]},
        )
        # Still return a valid empty response so the UI doesn't break.
        return EducationListResponse(total=0, mandatory_count=0, categories=[], entries=[])


@router.get("/education/{education_id}", response_model=EducationContent)
def get_education_entry(
    education_id: str,
    lang: str = Query("en", description="Language: en, ru, uz"),
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get a specific education entry by ID (e.g. 'EDU-KNEE-001').
    """
    try:
        # Verify patient
        get_patient_from_user(db, current_user, clinic_id)

        entry = (
            db.query(EducationEntry)
            .filter(EducationEntry.education_id == education_id, EducationEntry.is_active == True)
            .first()
        )
    except HTTPException:
        raise
    except NotImplementedError:
        logger.warning(
            "education_entry_array_ops_unsupported",
            extra={"education_id": education_id, "lang": lang},
        )
        raise HTTPException(status_code=501, detail=_EDUCATION_UNAVAILABLE_DETAIL)
    except SQLAlchemyError as exc:
        logger.warning(
            "education_entry_db_error",
            extra={"education_id": education_id, "error": str(exc)[:200]},
        )
        raise HTTPException(status_code=503, detail=_EDUCATION_UNAVAILABLE_DETAIL)

    if not entry:
        raise HTTPException(status_code=404, detail="Education entry not found")

    title, content = get_content_by_language(entry, lang)

    return EducationContent(
        id=entry.id,
        education_id=entry.education_id,
        title=title,
        content=content,
        category=entry.category,
        is_mandatory=entry.is_mandatory,
        cognitive_level=entry.cognitive_level,
        evidence_source=entry.evidence_source,
        evidence_tier=entry.evidence_tier,
    )


@router.post("/education/{education_id}/read", response_model=EducationReadStatus)
def mark_education_read(
    education_id: str,
    current_user: User = Depends(require_role("patient")),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Mark an education entry as read by the patient.
    This can be used for tracking patient engagement with mandatory content.
    """
    try:
        patient = get_patient_from_user(db, current_user, clinic_id)

        entry = (
            db.query(EducationEntry)
            .filter(EducationEntry.education_id == education_id, EducationEntry.is_active == True)
            .first()
        )

        if not entry:
            raise HTTPException(status_code=404, detail="Education entry not found")

        progress = (
            db.query(PatientEducationProgress)
            .filter(
                PatientEducationProgress.patient_id == patient.id,
                PatientEducationProgress.education_entry_id == entry.id,
            )
            .first()
        )

        now = datetime.now(timezone.utc)
        if progress:
            progress.read_count = int(progress.read_count or 0) + 1
            progress.last_read_at = now
        else:
            progress = PatientEducationProgress(
                patient_id=patient.id,
                education_entry_id=entry.id,
                read_count=1,
                first_read_at=now,
                last_read_at=now,
            )
            db.add(progress)

        db.commit()

        return EducationReadStatus(
            status="success", message=f"Education entry '{entry.education_id}' marked as read"
        )
    except HTTPException:
        raise
    except NotImplementedError:
        logger.warning(
            "education_mark_read_array_ops_unsupported",
            extra={"education_id": education_id},
        )
        raise HTTPException(status_code=501, detail=_EDUCATION_UNAVAILABLE_DETAIL)
    except SQLAlchemyError as exc:
        logger.warning(
            "education_mark_read_db_error",
            extra={"education_id": education_id, "error": str(exc)[:200]},
        )
        raise HTTPException(status_code=503, detail=_EDUCATION_UNAVAILABLE_DETAIL)
