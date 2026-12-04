"""
Admin Registry API — CRUD for exercise_library, safety_rules, medication_rules, etc.
Zero-hardcoding: all medical data managed via API.
"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import func, or_
from pydantic import BaseModel, Field
from typing import Annotated, Optional, List, Literal

from app.db.database import get_db
from app.api.deps import require_role
from app.models.exercise_library import ExerciseLibrary
from app.models.plan_exercise import PlanExercise
from app.models.safety_rule import SafetyRule
from app.models.evidence_society import EvidenceSociety
from app.models.exercise_cache import ExerciseCache
from app.services.db_exercise_registry import refresh_cache

from app.schemas.responses import (
    AdminExerciseListResponse,
    AdminExerciseResponse,
    AdminExerciseStatsResponse,
    SafetyRuleListResponse,
    SocietyListResponse,
    CachedExerciseListResponse,
    SeederResponse,
    AdminMutationResponse,
)

router = APIRouter()


# ── Exercise Library ────────────────────────────────────────


class ExerciseCreate(BaseModel):
    exercise_id: str = Field(..., min_length=3, max_length=100)
    canonical_name: str = Field(..., min_length=3)
    specialty: str = Field(..., min_length=2)
    body_region: Optional[str] = None
    allowed_phases: Optional[List[str]] = None
    applicable_conditions: Optional[List[str]] = None
    evidence_level: Optional[str] = None
    evidence_source: Optional[str] = None
    video_url: Optional[str] = None


class ExerciseUpdate(BaseModel):
    canonical_name: Optional[str] = None
    is_active: Optional[bool] = None
    video_url: Optional[str] = None
    allowed_phases: Optional[List[str]] = None
    evidence_level: Optional[str] = None


@router.get("/exercises", response_model=AdminExerciseListResponse)
def list_exercises(
    specialty: Optional[str] = None,
    body_region: Optional[str] = None,
    active_only: bool = True,
    limit: int = Query(default=50, le=5000),
    offset: int = 0,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """List exercises with filters."""
    q = db.query(ExerciseLibrary)
    if active_only:
        q = q.filter(ExerciseLibrary.is_active == True)
    if specialty:
        q = q.filter(ExerciseLibrary.specialty == specialty)
    if body_region:
        q = q.filter(ExerciseLibrary.body_region == body_region)

    total = q.count()
    exercises = q.order_by(ExerciseLibrary.exercise_id).offset(offset).limit(limit).all()
    return {"total": total, "exercises": [e.to_dict() for e in exercises]}


def _commit_registry_write(db: Session) -> None:
    """Commit a registry write, or answer 409 when it would leave one specialty
    listing a name with different safety levels (RC-031; the model's flush guard
    decides, app.core.registry_identity). Nothing is written on refusal."""
    from app.core.registry_identity import RegistryIdentityConflictError

    try:
        db.commit()
    except RegistryIdentityConflictError as exc:
        db.rollback()
        raise HTTPException(409, {"code": exc.code, "conflict_groups": exc.groups}) from exc


@router.post("/exercises", response_model=AdminExerciseResponse)
def create_exercise(
    ex: ExerciseCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """Add new exercise to library — no code change needed."""
    existing = (
        db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id == ex.exercise_id).first()
    )
    if existing:
        raise HTTPException(400, f"Exercise '{ex.exercise_id}' already exists")

    new_ex = ExerciseLibrary(**ex.model_dump())
    db.add(new_ex)
    _commit_registry_write(db)
    refresh_cache(db)
    return {"status": "created", "id": new_ex.id, "exercise_id": new_ex.exercise_id}


@router.put("/exercises/{exercise_id}", response_model=AdminExerciseResponse)
def update_exercise(
    exercise_id: str,
    update: ExerciseUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """Update exercise — no code change needed."""
    ex = db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id == exercise_id).first()
    if not ex:
        raise HTTPException(404, f"Exercise '{exercise_id}' not found")

    for field, value in update.model_dump(exclude_unset=True).items():
        setattr(ex, field, value)
    _commit_registry_write(db)
    refresh_cache(db)
    return {"status": "updated", "exercise_id": ex.exercise_id, "updated": True}


@router.get("/exercises/stats", response_model=AdminExerciseStatsResponse)
def exercise_stats(
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """Exercise library statistics."""
    total = db.query(ExerciseLibrary).filter(ExerciseLibrary.is_active == True).count()
    by_specialty = (
        db.query(ExerciseLibrary.specialty, func.count(ExerciseLibrary.id))
        .filter(ExerciseLibrary.is_active == True)
        .group_by(ExerciseLibrary.specialty)
        .all()
    )

    return {
        "total_active": total,
        "by_specialty": {s: c for s, c in by_specialty},
        "source": "database",
    }


# ── Suggested Exercises (from plan generation) ──────────────


class SuggestedExercise(BaseModel):
    exercise_id: str
    exercise_name: str
    body_region: Optional[str] = None
    usage_count: int
    prefix_type: str  # "WEB_EVIDENCE" | "UNVERIFIED"
    already_in_registry: bool


@router.get("/exercises/suggested", response_model=List[SuggestedExercise])
def get_suggested_exercises(
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """Return exercises used in generated plans that are NOT in the registry.

    These are exercises that the AI picked using WEB_EVIDENCE_ or UNVERIFIED_
    prefix because they weren't in the registry. Admin should review and
    formally add them to ExerciseLibrary so future plans can use them cleanly.
    """
    UNVERIFIED_PREFIXES = ("WEB_EVIDENCE_", "UNVERIFIED_", "SAFE_FB_", "SAFE-FB-")

    rows = (
        db.query(
            PlanExercise.exercise_id,
            PlanExercise.exercise_name,
            PlanExercise.body_region,
            func.count(PlanExercise.id).label("usage_count"),
        )
        .filter(or_(*[PlanExercise.exercise_id.like(f"{p}%") for p in UNVERIFIED_PREFIXES]))
        .group_by(
            PlanExercise.exercise_id,
            PlanExercise.exercise_name,
            PlanExercise.body_region,
        )
        .order_by(func.count(PlanExercise.id).desc())
        .all()
    )

    # Check which ones are already formalized in ExerciseLibrary
    exercise_ids_in_registry = {e.exercise_id for e in db.query(ExerciseLibrary.exercise_id).all()}

    result = []
    for exercise_id, exercise_name, body_region, usage_count in rows:
        prefix_type = "WEB_EVIDENCE" if exercise_id.startswith("WEB_EVIDENCE_") else "UNVERIFIED"
        result.append(
            SuggestedExercise(
                exercise_id=exercise_id,
                exercise_name=exercise_name or exercise_id,
                body_region=body_region,
                usage_count=int(usage_count),
                prefix_type=prefix_type,
                already_in_registry=exercise_id in exercise_ids_in_registry,
            )
        )

    return result


# ── Safety Rules ────────────────────────────────────────────


class SafetyRuleCreate(BaseModel):
    rule_code: str
    name: str
    triggers: List[str]
    verdict: str  # BLOCK, RESTRICT
    severity: str  # CRITICAL, HIGH, MODERATE
    escalation: str
    source: Optional[str] = None


@router.get("/safety-rules", response_model=SafetyRuleListResponse)
def list_safety_rules(
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    rules = db.query(SafetyRule).filter(SafetyRule.is_active == True).all()
    items = [
        {
            "rule_code": r.rule_code,
            "name": r.name,
            "verdict": r.verdict,
            "severity": r.severity,
            "triggers_count": len(r.triggers or []),
            "can_be_removed": r.can_be_removed,
        }
        for r in rules
    ]
    return {"rules": items, "total": len(items)}


@router.post("/safety-rules", response_model=AdminMutationResponse)
def create_safety_rule(
    rule: SafetyRuleCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    existing = db.query(SafetyRule).filter(SafetyRule.rule_code == rule.rule_code).first()
    if existing:
        raise HTTPException(400, f"Rule '{rule.rule_code}' already exists")
    new_rule = SafetyRule(**rule.model_dump(), can_be_removed=True)
    db.add(new_rule)
    db.commit()
    return {"status": "created", "id": new_rule.id, "rule_code": new_rule.rule_code}


# ── Medication Rules ────────────────────────────────────────


# ── Evidence Societies ──────────────────────────────────────


@router.get("/societies", response_model=SocietyListResponse)
def list_societies(
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    societies = db.query(EvidenceSociety).filter(EvidenceSociety.is_whitelisted == True).all()
    items = [{"code": s.code, "full_name": s.full_name, "category": s.category} for s in societies]
    return {"societies": items, "total": len(items)}


# ── Exercise Cache (LLM-discovered) ────────────────────────


@router.get("/exercise-cache", response_model=CachedExerciseListResponse)
def list_cached_exercises(
    status: Annotated[
        Optional[str],
        Query(description="Filter the preserved recorded_status, not current publication eligibility."),
    ] = None,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    q = db.query(ExerciseCache)
    if status:
        q = q.filter(ExerciseCache.status == status)
    cached = q.order_by(ExerciseCache.created_at.desc()).limit(100).all()
    # Resolve the bounded page in one query. Never turn a historical storage
    # flag into a current publication claim, and do not introduce an N+1 read.
    libraries = {
        row.exercise_id: row
        for row in db.query(ExerciseLibrary).filter(
            ExerciseLibrary.exercise_id.in_([row.exercise_id for row in cached])
        ).all()
    } if cached else {}
    items = [
        {
            **_cached_publication_state(c, libraries.get(c.exercise_id)),
            "canonical_name": c.canonical_name,
            "quality_score": c.quality_score,
            "times_used": c.times_used,
        }
        for c in cached
    ]
    return {"exercises": items, "total": len(items)}


class CachedExerciseReviewResponse(BaseModel):
    exercise_id: str
    status: Literal["approved", "promoted"]  # Review accepted, or existing publication verified.
    recorded_status: str
    review_status: Literal["recorded", "legacy_unattributed"]
    promotion_status: Literal["pending", "conflict", "already_available"]
    promoted: bool
    historical_promotion_recorded: bool
    existing_library_eligible: bool
    unmet_prerequisites: List[str]
    conflicting_fields: List[str]


def _cached_library_conflicts(cached, library) -> List[str]:
    """Conservatively compare supplied content; never merge it into a reviewed row."""
    expected = {
        "canonical_name": cached.canonical_name,
        "specialty": cached.specialty,
        "evidence_source": cached.evidence_source,
        "source_registry": "llm_cache",
    }
    for field in ("display_name", "body_region"):
        if getattr(cached, field) is not None:
            expected[field] = getattr(cached, field)
    conflicts = {
        field for field, value in expected.items() if getattr(library, field, None) != value
    }
    # Cache JSON has no versioned schema. Unknown fields cannot prove that a
    # candidate is the same content that was previously reviewed for publication.
    content_fields = {
        "exercise_id",
        "canonical_name",
        "display_name",
        "instructions",
        "aliases",
        "specialty",
        "body_system",
        "body_region",
        "category",
        "subcategory",
        "allowed_phases",
        "applicable_conditions",
        "contraindications",
        "precautions",
        "evidence_level",
        "evidence_source",
        "safety_level",
        "default_sets",
        "default_reps",
        "default_hold",
        "default_frequency",
        "progression_criteria",
        "equipment_needed",
        "supervision_level",
        "dosage_ranges",
        "equipment_materials",
        "exercise_tags",
        "evidence_pmids",
        "icf_codes",
        "next_exercise_id",
        "prerequisite_exercise_id",
        "difficulty_rank",
        "video_url",
        "thumbnail_url",
    }
    data = cached.exercise_data
    if not isinstance(data, dict):
        conflicts.add("exercise_data")
    else:
        for field, value in data.items():
            if field not in content_fields or getattr(library, field, None) != value:
                conflicts.add(f"exercise_data.{field}")
    return sorted(conflicts)


def _cached_publication_state(cached, library) -> dict:
    """One read-only projection for review responses and historical list rows."""
    conflicts = _cached_library_conflicts(cached, library) if library else []
    # Same predicate as the assembled engine's ExerciseLibrary.offerable(). Do
    # not rely on the host-only model's historical default of approved.
    eligible = bool(library and library.is_active and library.approval_status == "approved")
    data = cached.exercise_data if isinstance(cached.exercise_data, dict) else {}
    instructions = data.get("instructions")
    has_instructions = (
        isinstance(instructions, dict)
        and bool(instructions)
        and all(isinstance(text, str) and text.strip() for text in instructions.values())
    )
    has_source = isinstance(cached.evidence_source, str) and bool(cached.evidence_source.strip())
    # Historical availability is reported only with both a recorded link and
    # matching supplied content. This is not a new clinical/permission approval.
    available = bool(
        cached.status in {"approved", "promoted"}
        and cached.promoted_to_library
        and eligible
        and not conflicts
        and has_instructions
        and has_source
    )
    unmet = []
    if not available:
        unmet.append("candidate_publication_workflow_required")
        unmet.append("usage_permission_review_required")
        if cached.status not in {"approved", "promoted"}:
            unmet.append("candidate_review_required")
        if not eligible or conflicts or not cached.promoted_to_library:
            unmet.append("registry_clinical_approval_required")
        if not has_instructions:
            unmet.append("source_instructions_required")
        if not has_source:
            unmet.append("source_provenance_required")
        if not isinstance(cached.specialty, str) or not cached.specialty.strip():
            unmet.append("specialty_required")
        if conflicts:
            unmet.append("existing_library_content_conflict")
        elif library and not cached.promoted_to_library:
            unmet.append("candidate_library_link_unverified")
        if library and not library.is_active:
            unmet.append("registry_asset_inactive")
    return {
        "exercise_id": cached.exercise_id,
        # Preserve historical storage without echoing a stale promotion claim
        # to clients that only understand the original status field.
        "status": "promoted" if available else "approved" if cached.status == "promoted" else cached.status,
        "recorded_status": cached.status,
        "review_status": "rejected" if cached.status == "rejected"
        else "not_reviewed" if cached.status not in {"approved", "promoted"}
        else "recorded" if cached.approved_by is not None else "legacy_unattributed",
        "promotion_status": "already_available"
        if available
        else "conflict"
        if conflicts
        else "pending",
        "promoted": available,
        "historical_promotion_recorded": bool(cached.promoted_to_library),
        "existing_library_eligible": eligible,
        "unmet_prerequisites": unmet,
        "conflicting_fields": conflicts,
    }


@router.post("/exercise-cache/{exercise_id}/approve", response_model=CachedExerciseReviewResponse)
def approve_cached_exercise(
    exercise_id: str,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """Record candidate review; publishing a reusable asset requires a separate workflow."""
    cached = (
        db.query(ExerciseCache)
        .filter(ExerciseCache.exercise_id == exercise_id)
        .with_for_update()
        .first()
    )
    if not cached:
        raise HTTPException(404, f"Cached exercise '{exercise_id}' not found")
    # Replays preserve the original reviewer and count, including unattributed
    # legacy records. Row locks serialize actual review transitions.
    if cached.status not in {"approved", "promoted"}:
        cached.status = "approved"
        cached.times_approved = (cached.times_approved or 0) + 1
        cached.approved_by = current_user.id
    library = (
        db.query(ExerciseLibrary)
        .filter(ExerciseLibrary.exercise_id == exercise_id)
        .with_for_update()
        .first()
    )
    result = _cached_publication_state(cached, library)
    db.commit()
    return result


# ── Seeder endpoint ─────────────────────────────────────────


@router.post("/seed", response_model=SeederResponse)
def run_seeder(
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """Seed DB from hardcoded registries. Idempotent."""
    from app.services.db_seeder import seed_all

    results = seed_all(db)
    return {"status": "complete", "seeded": results}


@router.post("/verify-videos", response_model=dict)
def run_video_verification(
    limit: Optional[int] = Query(None, ge=1, le=5000),
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin")),
):
    """Promote resolvable placeholder videos to 'verified' so they surface.

    Registry videos seed as 'placeholder'; every patient-facing read gates on
    'verified'. This is the single step that confirms an asset actually resolves
    and flips it. Run after uploading videos. Idempotent; safe to re-run.
    Optional `limit` caps how many rows are checked per call (long HEAD sweeps).
    """
    from app.services.video_verification import verify_exercise_videos

    summary = verify_exercise_videos(db, limit=limit)
    return {"status": "complete", "summary": summary}


@router.post("/seed/education", response_model=dict)
def run_education_seeder(
    current_user=Depends(require_role("admin")),
):
    """Education content (clinical cases, CME events, doctor feeds/questions,
    patient cards) is NOT seeded — it is generated per-patient at runtime by the
    LLM pipeline (see UzCure_NewsDR.md RULE 1: no hardcoded medical knowledge).
    The old static `run_education_seeds` was removed by design; this endpoint no
    longer imports it (that import raised ImportError -> 500). Return a truthful
    no-op instead of pretending to seed."""
    return {
        "status": "skipped",
        "message": (
            "Education content is generated per-patient at runtime by the LLM "
            "pipeline; there is no static education seed to run."
        ),
    }
