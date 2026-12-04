"""
Plan Exercises API Endpoints
============================
Doctor management of exercises within rehab plans.
Includes video URL validation and evidence-based binding.
"""

import re
import uuid
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.api.deps.plan_access import doctor_holds_plan
from app.db.database import get_db
from app.api.deps import get_current_user, get_current_clinic_id
from app.core.secure_logging import mask_phone
from app.models.user import User
from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from app.services.exercise_schedule import clamp_days_per_week, parse_days_per_week
from app.models.ai_audit_log import AIAuditLog
from app.core.messages import get_message, MessageKey

# Only an unapproved manual draft may use these historical row endpoints.
# Generated/imported artifacts and published versions use the revision-bound
# composer path, including preview/confirmation and subsequent approval.
def _assert_plan_editable(plan: RehabPlan) -> None:
    if (plan.status or "").lower() not in {"draft", "validated"} or plan.is_approved or getattr(plan, "is_current_version", None) is False:
        raise HTTPException(status_code=409, detail=get_message(MessageKey.PLAN_VERSION_REVIEW_REQUIRED))
    if getattr(plan, "ai_raw_response", None) or getattr(plan, "ai_provider", None):
        raise HTTPException(status_code=409, detail=get_message(MessageKey.PLAN_VERSION_REVIEW_REQUIRED))


def _writable_manual_plan(db: Session, user: User, plan_id: int, clinic_id: int) -> RehabPlan:
    if user.role != "doctor":
        raise HTTPException(status_code=403, detail=get_message(MessageKey.ACCESS_DENIED))
    # The fresh locked row serializes against plan approval and defeats stale
    # identity-map state. Keep the lock through the route's write transaction.
    plan = verify_doctor_access(db, user, plan_id, clinic_id, for_update=True)
    _assert_plan_editable(plan)
    from app.models.plan_generation_job import PlanGenerationJob
    generated = db.query(PlanGenerationJob.id).filter(PlanGenerationJob.plan_id == plan_id).first()
    if generated is not None:
        raise HTTPException(status_code=409, detail=get_message(MessageKey.PLAN_VERSION_REVIEW_REQUIRED))
    return plan


def _assert_no_unconfirmed_media(request: "ExerciseCreate", exercise=None) -> None:
    # Absence may be retained/cleared on a mutable manual draft, but neither a
    # source label nor a raw URL may introduce new confirmation authority.
    existing = getattr(exercise, "video_url", None)
    if request.video_url and request.video_url != existing:
        raise HTTPException(status_code=409, detail=get_message(MessageKey.VIDEO_PREVIEW_CONFIRM_REQUIRED))
    if request.video_url and (
        request.video_source != getattr(exercise, "video_source", None)
        or request.thumbnail_url != getattr(exercise, "thumbnail_url", None)
    ):
        raise HTTPException(status_code=409, detail=get_message(MessageKey.VIDEO_PREVIEW_CONFIRM_REQUIRED))


def _audit_exercise_change(
    db: Session, user: User, plan: RehabPlan, action: str, summary: str
) -> None:
    db.add(
        AIAuditLog(
            audit_id=str(uuid.uuid4()),
            patient_id=plan.patient_id,
            doctor_id=user.id,
            user_id=user.id,
            action_type=action,
            input_summary=summary,
            status="completed",
        )
    )


from app.schemas.responses import StatusResponse

router = APIRouter()


# ===== VALIDATION HELPERS =====


def validate_video_url(url: Optional[str]) -> Optional[str]:
    """Validate video URL format."""
    if not url:
        return None

    url = url.strip()

    # Allow common video hosting patterns
    valid_patterns = [
        r"^https?://(www\.)?(youtube\.com|youtu\.be)/",
        r"^https?://(www\.)?vimeo\.com/",
        r"^https?://(www\.)?dailymotion\.com/",
        r"^https?://(www\.)?wistia\.com/",
        r"^https?://.*\.(mp4|webm|mov|avi)(\?.*)?$",
        r"^https?://(player\.)?vimeo\.com/",
        r"^https?://.*physiotec.*",
        r"^https?://.*hep2go.*",
        r"^https?://.*medbridge.*",
        r"^https?://.*exerciseprescription.*",
    ]

    for pattern in valid_patterns:
        if re.match(pattern, url, re.IGNORECASE):
            return url

    # Allow any HTTPS URL as fallback (for custom hosting)
    if url.startswith("https://"):
        return url

    raise ValueError(f"Invalid video URL format: {url}")


def validate_phone_number(phone: Optional[str]) -> Optional[str]:
    """Standardize phone number format."""
    if not phone:
        return None

    # Remove all non-digit characters
    digits = re.sub(r"[^\d]", "", phone)

    # Handle Uzbekistan numbers
    if len(digits) == 9:
        digits = "998" + digits
    elif len(digits) == 12 and digits.startswith("998"):
        pass  # Already correct
    elif len(digits) == 13 and digits.startswith("998"):
        digits = digits[1:]  # Remove extra digit

    if len(digits) != 12:
        raise ValueError(f"Invalid phone number: {mask_phone(phone)}")

    return "+" + digits


# ===== SCHEMAS =====


class ExerciseCreate(BaseModel):
    """Schema for creating/updating exercises with validation."""

    exercise_name: str = Field(..., min_length=2, max_length=200)
    exercise_id: Optional[str] = Field(None, min_length=3, max_length=100)
    exercise_description: Optional[str] = Field(None, max_length=2000)
    target_area: Optional[str] = Field(None, max_length=100)

    # Video binding
    video_url: Optional[str] = None
    thumbnail_url: Optional[str] = None
    video_source: Optional[str] = Field(None, max_length=200)
    video_evidence_level: Optional[str] = Field(None, pattern=r"^[A-C]$")

    # Prescription. S9: no dose is supplied by default. A 3 x 10 "daily" default
    # put a dose nobody prescribed on any exercise added without one; the doctor
    # states sets, reps and frequency, or the request is refused (422).
    sets: int = Field(..., ge=1, le=20)
    reps: int = Field(..., ge=1, le=100)
    hold_seconds: Optional[int] = Field(None, ge=1, le=120)
    duration_minutes: Optional[int] = Field(None, ge=1, le=60)
    frequency: str = Field(..., min_length=1, max_length=50)

    # Safety
    stop_if_pain_exceeds: int | None = Field(default=None, ge=1, le=10)
    precautions: Optional[str] = Field(None, max_length=1000)
    contraindications: Optional[str] = Field(None, max_length=1000)

    # Order
    sort_order: int = Field(default=0, ge=0)

    @field_validator("video_url")
    @classmethod
    def validate_video(cls, v):
        return validate_video_url(v)

    @field_validator("thumbnail_url")
    @classmethod
    def validate_thumbnail(cls, v):
        if v and not v.startswith("https://"):
            raise ValueError("Thumbnail URL must use HTTPS")
        return v


class ExerciseOut(BaseModel):
    """Schema for exercise output."""

    id: int
    plan_id: int
    exercise_name: str
    exercise_description: Optional[str] = None
    target_area: Optional[str] = None
    video_url: Optional[str] = None
    thumbnail_url: Optional[str] = None
    video_source: Optional[str] = None
    video_evidence_level: Optional[str] = None
    sets: int | None
    reps: int | None
    hold_seconds: Optional[int] = None
    duration_minutes: Optional[int] = None
    frequency: str | None
    stop_if_pain_exceeds: int | None
    precautions: Optional[str] = None
    contraindications: Optional[str] = None
    # F2: guideline citation for a registry-backed exercise (evidence_source, e.g.
    # "ESSKA 2016") + its GRADE (evidence_level A/B/C). Persisted on the delivered
    # plan so the "cited" grounding survives to the plan view, not only the
    # generation result. Null for AI-invented exercises.
    evidence_source: Optional[str] = None
    evidence_level: Optional[str] = None
    sort_order: int
    is_active: bool

    # A row without a recorded dose is answered without one (S9): sets, reps and
    # frequency stay null rather than being shown as an invented 3 x 10 "daily".
    @field_validator("sort_order", mode="before")
    @classmethod
    def _coerce_sort_order(cls, v):
        return 0 if v is None else v

    @field_validator("frequency", mode="before")
    @classmethod
    def _blank_frequency_is_unrecorded(cls, v):
        return v or None

    @field_validator("is_active", mode="before")
    @classmethod
    def _coerce_active(cls, v):
        return True if v is None else v

    model_config = ConfigDict(from_attributes=True)


def build_exercise_id(name: str, provided_id: Optional[str]) -> str:
    """Ensure non-null exercise_id for DB writes while staying backward compatible."""
    if provided_id and provided_id.strip():
        return provided_id.strip()
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    if not slug:
        slug = "custom_exercise"
    return f"custom_{slug}_001"


# ===== ACCESS CONTROL =====


def verify_doctor_access(
    db: Session, current_user: User, plan_id: int, clinic_id: int, *, for_update: bool = False
) -> RehabPlan:
    """Verify doctor has access to this plan."""

    if current_user.role not in ["doctor", "nurse", "caregiver"]:  # CRITICAL-16 FIX; admin refused
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=get_message(MessageKey.ACCESS_DENIED)
        )

    query = db.query(RehabPlan).filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
    if for_update:
        query = query.populate_existing().with_for_update()
    plan = query.first()

    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.PLAN_NOT_FOUND)
        )

    # The doctor who treats the plan's patient now; for a plan with no patient
    # yet, its author (app/api/deps/plan_access.py). Authorship alone no longer
    # admits a doctor whose assignment ended. (The former "admin: return plan"
    # shortcut is gone: a plan is clinical content, app/api/deps/patient_access.py.)
    if not doctor_holds_plan(db, current_user.id, plan, clinic_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.NOT_ASSIGNED_TO_PATIENT),
        )

    return plan


# ===== ENDPOINTS =====


@router.get("/plan/{plan_id}/exercises", response_model=List[ExerciseOut])
def list_plan_exercises(
    plan_id: int,
    include_inactive: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """List all exercises in a rehab plan."""
    verify_doctor_access(db, current_user, plan_id, clinic_id)

    query = db.query(PlanExercise).filter(PlanExercise.plan_id == plan_id)

    if not include_inactive:
        query = query.filter(PlanExercise.is_active == True)

    exercises = query.order_by(PlanExercise.sort_order).all()

    return exercises


@router.post("/plan/{plan_id}/exercises", response_model=ExerciseOut)
def add_exercise_to_plan(
    plan_id: int,
    request: ExerciseCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Add a new exercise to a rehab plan."""
    plan = _writable_manual_plan(db, current_user, plan_id, clinic_id)
    _assert_no_unconfirmed_media(request)

    exercise = PlanExercise(
        plan_id=plan_id,
        clinic_id=clinic_id,
        exercise_id=build_exercise_id(request.exercise_name, request.exercise_id),
        exercise_name=request.exercise_name,
        exercise_description=request.exercise_description,
        target_area=request.target_area,
        video_url=request.video_url,
        thumbnail_url=request.thumbnail_url if request.video_url else None,
        video_source=request.video_source if request.video_url else None,
        video_evidence_level=request.video_evidence_level if request.video_url else None,
        sets=request.sets,
        reps=request.reps,
        hold_seconds=request.hold_seconds,
        duration_minutes=request.duration_minutes,
        frequency=request.frequency,
        days_per_week=clamp_days_per_week(getattr(request, "days_per_week", None))
        or parse_days_per_week(request.frequency),
        stop_if_pain_exceeds=request.stop_if_pain_exceeds,
        precautions=request.precautions,
        contraindications=request.contraindications,
        sort_order=request.sort_order,
        is_active=True,
    )

    db.add(exercise)
    _audit_exercise_change(
        db,
        current_user,
        plan,
        "plan_exercise_added",
        f"Exercise '{request.exercise_name}' added to plan {plan_id}",
    )
    db.commit()
    db.refresh(exercise)

    return exercise


@router.put("/exercise/{exercise_id}", response_model=ExerciseOut)
def update_exercise(
    exercise_id: int,
    request: ExerciseCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Update an existing exercise in a plan."""
    exercise = db.query(PlanExercise).filter(PlanExercise.id == exercise_id).first()

    if not exercise:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.EXERCISE_NOT_FOUND)
        )

    plan = _writable_manual_plan(db, current_user, exercise.plan_id, clinic_id)

    db.refresh(exercise)
    _assert_no_unconfirmed_media(request, exercise)

    # Update all fields
    exercise.exercise_name = request.exercise_name
    exercise.exercise_description = request.exercise_description
    exercise.target_area = request.target_area
    exercise.video_url = request.video_url
    exercise.thumbnail_url = request.thumbnail_url if request.video_url else None
    exercise.video_source = request.video_source if request.video_url else None
    exercise.video_evidence_level = request.video_evidence_level if request.video_url else None
    exercise.sets = request.sets
    exercise.reps = request.reps
    exercise.hold_seconds = request.hold_seconds
    exercise.duration_minutes = request.duration_minutes
    exercise.frequency = request.frequency
    # THE SCHEDULE FOLLOWS days_per_week, NOT THE LABEL.
    #
    # `frequency` is a localized human string; `resolve_days_per_week` prefers
    # the structured `days_per_week`, and this handler updated only the label.
    # So a doctor reducing a delivered plan from daily to "3 times per week"
    # changed the words on screen and nothing else -- the patient kept
    # exercising seven days a week against a prescription that said three.
    _parsed = parse_days_per_week(request.frequency)
    if _parsed is not None:
        exercise.days_per_week = clamp_days_per_week(_parsed)
    exercise.stop_if_pain_exceeds = request.stop_if_pain_exceeds
    exercise.precautions = request.precautions
    exercise.contraindications = request.contraindications
    exercise.sort_order = request.sort_order

    _audit_exercise_change(
        db,
        current_user,
        plan,
        "plan_exercise_updated",
        f"Exercise {exercise_id} updated on plan {exercise.plan_id}",
    )
    db.commit()
    db.refresh(exercise)

    return exercise


@router.patch("/exercise/{exercise_id}/video", response_model=StatusResponse)
def bind_video_to_exercise(
    exercise_id: int,
    video_url: str,
    evidence_level: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Refuse the old direct attachment path without writing invisible media."""
    exercise = db.query(PlanExercise).filter(PlanExercise.id == exercise_id).first()
    if not exercise:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.EXERCISE_NOT_FOUND))
    _writable_manual_plan(db, current_user, exercise.plan_id, clinic_id)
    raise HTTPException(status_code=409, detail=get_message(MessageKey.VIDEO_PREVIEW_CONFIRM_REQUIRED))


@router.delete("/exercise/{exercise_id}", response_model=StatusResponse)
def delete_exercise(
    exercise_id: int,
    hard_delete: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Soft delete (or hard delete) an exercise from a plan."""
    exercise = db.query(PlanExercise).filter(PlanExercise.id == exercise_id).first()

    if not exercise:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.EXERCISE_NOT_FOUND)
        )

    plan = _writable_manual_plan(db, current_user, exercise.plan_id, clinic_id)

    _plan_id = exercise.plan_id
    if hard_delete:
        db.delete(exercise)
    else:
        exercise.is_active = False

    _audit_exercise_change(
        db,
        current_user,
        plan,
        "plan_exercise_removed",
        f"Exercise {exercise_id} removed from plan {_plan_id}",
    )
    db.commit()

    return {"status": "deleted", "exercise_id": exercise_id, "hard_delete": hard_delete}


@router.post("/exercise/{exercise_id}/reorder", response_model=StatusResponse)
def reorder_exercise(
    exercise_id: int,
    new_order: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Change the sort order of an exercise."""
    exercise = db.query(PlanExercise).filter(PlanExercise.id == exercise_id).first()

    if not exercise:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.EXERCISE_NOT_FOUND))

    plan = _writable_manual_plan(db, current_user, exercise.plan_id, clinic_id)
    exercise.sort_order = new_order
    _audit_exercise_change(db, current_user, plan, "plan_exercise_reordered",
        f"Exercise {exercise_id} reordered on plan {exercise.plan_id}")
    db.commit()

    return {
        "status": "ok",
        "message": "Order updated",
        "exercise_id": exercise_id,
        "new_order": new_order,
    }
