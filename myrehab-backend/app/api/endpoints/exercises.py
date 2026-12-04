"""
Exercises API Endpoints v3.0
============================
Provides access to all exercise registries (Neuro, Ortho, Cardiac).
Total: 1441 exercises across 14 specialties (verified).

Created: January 2026
Version: 3.0.0
"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import String, func, or_
from typing import Optional
from app.models.user import User
from app.models.exercise_library import ExerciseLibrary
from app.db.database import get_db
from app.api.deps import get_current_user, get_current_clinic_id

from app.schemas.responses import MyExercisesResponse

router = APIRouter()


# ── Exercise Library (DB-backed, doctor-browsable reference data) ──────────
# Read-only browse of `exercise_library` (the canonical 1.5k-exercise registry).
# Returns plain dicts (no strict response_model) so the rich, optional JSON
# columns never trip ResponseValidationError.


@router.get("/library")
def list_exercise_library(
    q: Optional[str] = Query(None, description="Search term (>=2 chars)"),
    specialty: Optional[str] = Query(None, description="neuro | ortho | cardiac"),
    body_region: Optional[str] = Query(None, description="UL | LL | TRUNK | ..."),
    category: Optional[str] = None,
    has_video: Optional[bool] = None,
    limit: int = Query(40, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Browse the exercise library. Reference data — read-only, any authenticated user."""
    query = db.query(ExerciseLibrary).filter(ExerciseLibrary.is_active == True)
    if specialty:
        query = query.filter(ExerciseLibrary.specialty == specialty)
    if body_region:
        query = query.filter(ExerciseLibrary.body_region == body_region)
    if category:
        query = query.filter(ExerciseLibrary.category == category)
    if has_video is True:
        # "has video" means a CONFIRMED, playable video — not a placeholder URL
        # whose asset isn't uploaded yet. Gate on video_status.
        query = query.filter(
            ExerciseLibrary.video_url.isnot(None),
            ExerciseLibrary.video_url != "",
            ExerciseLibrary.video_status == "verified",
        )
    if q and len(q.strip()) >= 2:
        like = f"%{q.strip().lower()}%"
        query = query.filter(
            or_(
                func.lower(ExerciseLibrary.canonical_name).like(like),
                func.lower(func.cast(ExerciseLibrary.display_name, String)).like(like),
                func.lower(func.cast(ExerciseLibrary.aliases, String)).like(like),
            )
        )

    total = query.count()
    rows = query.order_by(ExerciseLibrary.canonical_name).offset(offset).limit(limit).all()
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "exercises": [e.to_dict() for e in rows],
    }


@router.get("/library/stats")
def exercise_library_stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Aggregate counts for the library header."""
    base = db.query(ExerciseLibrary).filter(ExerciseLibrary.is_active == True)
    total = base.count()
    by_specialty = dict(
        db.query(ExerciseLibrary.specialty, func.count(ExerciseLibrary.id))
        .filter(ExerciseLibrary.is_active == True)
        .group_by(ExerciseLibrary.specialty)
        .all()
    )
    with_video = base.filter(
        ExerciseLibrary.video_url.isnot(None),
        ExerciseLibrary.video_url != "",
        ExerciseLibrary.video_status == "verified",
    ).count()
    return {"total": total, "by_specialty": by_specialty, "with_video": with_video}


@router.get("/library/{exercise_id}")
def get_exercise_library_detail(
    exercise_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Full detail for one library exercise."""
    ex = db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id == exercise_id).first()
    if not ex:
        raise HTTPException(status_code=404, detail="Exercise not found")
    return ex.to_dict()


@router.get("/my", response_model=MyExercisesResponse)
def get_my_exercises(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Get exercises assigned to current patient."""
    from app.models.patient import Patient
    from app.models.rehab_plan import RehabPlan
    from app.models.plan_exercise import PlanExercise

    user_id = current_user.id

    patient = (
        db.query(Patient)
        .filter(
            Patient.user_id == user_id,
            Patient.clinic_id == clinic_id,
        )
        .first()
    )
    if not patient:
        return {"exercises": [], "message": "Patient profile not found"}

    active_plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient.id,
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.status == "active",
            RehabPlan.is_approved == True,
        )
        .first()
    )

    if not active_plan:
        return {"exercises": [], "message": "No active plan"}

    exercises = db.query(PlanExercise).filter(PlanExercise.plan_id == active_plan.id).all()

    return {
        "exercises": [
            {
                "id": ex.id,
                "exercise_id": ex.exercise_id,
                "name": ex.exercise_name,
                "sets": ex.sets,
                "reps": ex.reps,
                "duration_minutes": ex.duration_minutes,
                "instructions": ex.exercise_description,  # Bug1-fix: was ex.instructions
            }
            for ex in exercises
        ],
        "plan_id": active_plan.id,
        "count": len(exercises),
    }


# THE SPECIALTY ROUTER IS RETIRED (S9, product principle P2/P6).
#
# /registry/stats, /registry/{neuro,ortho,cardiac}, /registry/cardiac/post-sternotomy,
# /registry/search and /registry/{exercise_id} served the registry partitioned by a
# hardcoded specialty split (registry_compat NEURO/ORTHO/CARDIAC views) and filtered it by
# condition with a substring match on `applicable_conditions`; post-sternotomy returned a
# week-numbered safe-exercise list and phase from fixed week cut-offs (6/8/12), a disease
# template served as an API. Staging 2026-10-11 (staging-probes/S9b/before.txt): mounted,
# GET /registry/neuro 200, /registry/stats 200, /registry/cardiac/post-sternotomy 500. No web
# or mobile caller: the doctor browses the one canonical registry through /library. Every
# path under /registry answers 410 to a signed-in caller.
@router.api_route(
    "/registry/{legacy_path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    status_code=410,
    include_in_schema=False,
)
def specialty_registry_retired(legacy_path: str, current_user: User = Depends(get_current_user)):
    raise HTTPException(
        status_code=410,
        detail={
            "code": "SPECIALTY_REGISTRY_RETIRED",
            "message": "Browse the canonical exercise registry through /api/exercises/library.",
        },
    )
