"""
Patient Plan Detail - Consolidated API Endpoint
================================================
Single endpoint that returns all data needed for "Mening reabilitatsiya rejam" screen.
Combines: plan overview, today's exercises, recovery phases.

Mobile-optimized: Reduces API calls.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import Optional, List
from pydantic import BaseModel

from app.db.database import get_db
from app.api.deps import require_patient, get_user_id_as_int, get_current_clinic_id
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.daily_task import DailyTask
from app.domain.plan.lifecycle import PATIENT_VISIBLE_STATUSES
from app.core.messages import get_message, MessageKey
from app.core.clinic_time import clinic_today

router = APIRouter(prefix="/patient", tags=["Patient App"])


# ============================================================================
# RESPONSE SCHEMAS
# ============================================================================


class PlanOverviewCard(BaseModel):
    status: str
    status_label: str
    is_active: bool


class DurationCard(BaseModel):
    weeks: int
    label: str


class ExerciseCountCard(BaseModel):
    total: int
    label: str


class CompletionCard(BaseModel):
    percentage: int
    label: str


class ExerciseItem(BaseModel):
    id: int
    name: str
    sets: int
    reps: int
    duration_minutes: int
    is_completed: bool
    status: str


class RecoveryPhaseCard(BaseModel):
    recovery_score: int
    label: str


class PhaseItem(BaseModel):
    phase_number: int
    phase_name: str
    duration_weeks: int
    focus: str
    clinical_goals: List[str]
    exercises: List[str] = []
    is_current: bool
    is_completed: bool
    is_locked: bool


class AiProvenance(BaseModel):
    """Patient-facing SaMD transparency for the plan.

    Every plan is AI-drafted, and — by the delivery invariant — a plan only ever
    becomes patient-visible AFTER a doctor reviews and approves it (see
    PATIENT_VISIBLE_STATUSES). This surfaces that provenance to the patient so it
    is never hidden. `code` is a structured i18n key (no prose in the API — the
    client renders the localized disclosure), matching the escalation-reason
    pattern used elsewhere.
    """

    ai_assisted: bool
    doctor_approved: bool
    approved_at: Optional[str] = None
    code: str


def build_ai_provenance(plan: RehabPlan) -> AiProvenance:
    """Derive the patient-facing AI/approval disclosure from a plan.

    `ai_assisted` is true ONLY when a real AI payload backs the plan (never
    asserted for a hand-authored plan). A patient-visible plan is approved by the
    lifecycle invariant, so for that path `doctor_approved` is true and the code
    is the honest "AI-drafted, doctor-approved" disclosure. The pending/authored
    codes exist for completeness and cannot both-false-collapse to a wrong claim.
    """
    ai_assisted = bool(getattr(plan, "ai_raw_response", None))
    doctor_approved = bool(getattr(plan, "is_approved", False))
    if ai_assisted and doctor_approved:
        code = "ai_drafted_doctor_approved"
    elif ai_assisted:
        code = "ai_drafted_pending_review"
    else:
        code = "clinician_authored"
    approved_at = getattr(plan, "approved_at", None)
    return AiProvenance(
        ai_assisted=ai_assisted,
        doctor_approved=doctor_approved,
        approved_at=approved_at.isoformat() if approved_at else None,
        code=code,
    )


class PatientPlanDetailResponse(BaseModel):
    message: Optional[str] = None
    # Patient-facing AI provenance / doctor-approval disclosure (SaMD).
    ai_provenance: Optional[AiProvenance] = None
    # Top stat cards
    plan_status: PlanOverviewCard
    duration: DurationCard
    exercise_count: ExerciseCountCard
    completion: CompletionCard

    # Today's exercises
    today_exercises: List[ExerciseItem]
    today_completed: int
    today_total: int

    # Recovery phases
    recovery_phase: RecoveryPhaseCard
    phases: List[PhaseItem]

    # Plan details
    diagnosis: Optional[str]
    short_term_goals: Optional[str]
    long_term_goals: Optional[str]
    current_phase: int
    total_phases: int
    started_at: Optional[str] = None


# ============================================================================
# MAIN ENDPOINT
# ============================================================================


@router.get("/plan", response_model=PatientPlanDetailResponse)
def get_patient_plan_detail(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get all data for patient plan detail screen in a single call.

    Returns:
    - Plan status, duration, exercise count, completion stats
    - Today's exercises list
    - Recovery phase info
    - Plan goals and diagnosis
    """
    user_id = get_user_id_as_int(token_data)

    # Get patient
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

    # Get active plan
    plan = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient.id,
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.is_current_version == True,
            RehabPlan.status.in_([s.value for s in PATIENT_VISIBLE_STATUSES]),
        )
        .first()
    )

    if not plan:
        return PatientPlanDetailResponse(
            message=None,
            plan_status=PlanOverviewCard(
                status="none",
                status_label="none",
                is_active=False,
            ),
            duration=DurationCard(weeks=0, label="duration"),
            exercise_count=ExerciseCountCard(total=0, label="total"),
            completion=CompletionCard(percentage=0, label="completion"),
            today_exercises=[],
            today_completed=0,
            today_total=0,
            recovery_phase=RecoveryPhaseCard(recovery_score=0, label="recovery"),
            phases=[],
            diagnosis=None,
            short_term_goals=None,
            long_term_goals=None,
            current_phase=0,
            total_phases=0,
        )

    plan_status = PlanOverviewCard(
        status=plan.status,
        status_label=plan.status or "unknown",
        is_active=plan.status in {s.value for s in PATIENT_VISIBLE_STATUSES},
    )

    duration = DurationCard(weeks=plan.duration_weeks or 0, label="duration")

    # Strict tenancy: NULL clinic_id rows are repaired by
    # app/scripts/backfill_daily_task_clinic_id.py before this filter ships.
    clinic_filter = DailyTask.clinic_id == clinic_id
    total_exercises = (
        db.query(func.count(func.distinct(DailyTask.plan_exercise_id)))
        .filter(
            DailyTask.patient_id == patient.id,
            DailyTask.plan_id == plan.id,
            clinic_filter,
        )
        .scalar()
        or 0
    )
    exercise_count = ExerciseCountCard(total=total_exercises, label="total")

    total_tasks = (
        db.query(func.count(DailyTask.id))
        .filter(
            DailyTask.patient_id == patient.id,
            DailyTask.plan_id == plan.id,
            clinic_filter,
        )
        .scalar()
        or 0
    )
    completed_tasks = (
        db.query(func.count(DailyTask.id))
        .filter(
            DailyTask.patient_id == patient.id,
            DailyTask.plan_id == plan.id,
            DailyTask.completed_at.isnot(None),
            clinic_filter,
        )
        .scalar()
        or 0
    )
    completion_pct = int((completed_tasks / total_tasks * 100)) if total_tasks > 0 else 0
    completion = CompletionCard(percentage=completion_pct, label="completion")

    today = clinic_today()
    today_tasks = (
        db.query(DailyTask)
        .filter(
            DailyTask.patient_id == patient.id,
            DailyTask.scheduled_date == today,
            clinic_filter,
        )
        .all()
    )

    today_exercises = [
        ExerciseItem(
            id=task.plan_exercise_id or task.id,
            name=task.exercise_name or "Exercise",
            sets=task.prescribed_sets or 0,
            reps=task.prescribed_reps or 0,
            duration_minutes=task.prescribed_duration_minutes or 10,
            is_completed=task.completed_at is not None,
            status="completed" if task.completed_at else "pending",
        )
        for task in today_tasks
    ]

    today_completed = sum(1 for t in today_tasks if t.completed_at)
    today_total = len(today_tasks)

    recovery_phase = RecoveryPhaseCard(
        recovery_score=completion_pct,
        label="recovery",
    )

    # ===== Phases from ai_raw_response =====
    from collections import defaultdict

    from sqlalchemy import text

    from app.core.plan_normalizer import extract_phases_from_plan

    # Exercise names per phase — so the plan page can show, per phase, which
    # exercises it holds (the daily view repeats the same set for ~2 weeks, so
    # surfacing the whole phase reassures the patient nothing is stuck). Raw SQL
    # because phase_number/clinic_id live on the table but not the ORM model.
    names_by_phase: dict[int, list[str]] = defaultdict(list)
    pe_rows = db.execute(
        text(
            """
            SELECT phase_number, exercise_name
              FROM plan_exercises
             WHERE plan_id = :plan_id
               AND clinic_id = :clinic_id
               AND is_active = true
             ORDER BY phase_number, sort_order
            """
        ),
        {"plan_id": plan.id, "clinic_id": clinic_id},
    ).fetchall()
    for pnum_row, name in pe_rows:
        if name:
            names_by_phase[pnum_row or 0].append(name)

    current_phase_num = plan.current_phase_number or 1
    raw_phases = extract_phases_from_plan(plan.ai_raw_response or {})
    phase_items: list[PhaseItem] = []
    for p in raw_phases:
        pnum = p.get("phase_number", 0)
        phase_items.append(
            PhaseItem(
                phase_number=pnum,
                phase_name=p.get("phase_name") or p.get("title") or f"Phase {pnum}",
                duration_weeks=p.get("duration_weeks") or 2,
                focus=p.get("focus") or "",
                clinical_goals=p.get("clinical_goals") or [],
                exercises=names_by_phase.get(pnum, []),
                is_current=pnum == current_phase_num,
                is_completed=pnum < current_phase_num,
                is_locked=pnum > current_phase_num,
            )
        )

    started_dt = (
        plan.actual_start_date or plan.planned_start_date or plan.approved_at or plan.created_at
    )

    return PatientPlanDetailResponse(
        message=None,
        ai_provenance=build_ai_provenance(plan),
        plan_status=plan_status,
        duration=duration,
        exercise_count=exercise_count,
        completion=completion,
        today_exercises=today_exercises,
        today_completed=today_completed,
        today_total=today_total,
        recovery_phase=recovery_phase,
        phases=phase_items,
        diagnosis=plan.diagnosis,
        short_term_goals=plan.short_term_goals,
        long_term_goals=plan.long_term_goals,
        current_phase=current_phase_num,
        total_phases=plan.total_phases or len(phase_items) or 3,
        started_at=started_dt.isoformat() if started_dt else None,
    )
