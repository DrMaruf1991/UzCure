"""
Advanced Task Scheduler Service v2.0
=====================================
Converts approved AI plan → daily_tasks rows with:
- Phase-aware exercise selection (only current phase)
- Daily schedule slots (morning/afternoon/evening)
- Ramp-up support (reduced intensity first N days)
- Week-ahead generation (7 days pre-generated)
- Frequency-aware scheduling (daily, alternate, MWF, etc.)
- Auto-trigger on plan approval
"""

from datetime import datetime, date, timedelta
from app.core.clinic_time import clinic_date_of, clinic_today
from typing import List, Dict, Tuple, Any
from sqlalchemy.orm import Session
from sqlalchemy import and_
import logging

from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from app.models.daily_task import DailyTask

logger = logging.getLogger(__name__)


def _effective_phase_number(plan: "RehabPlan", target_date: date) -> int:
    """The phase whose exercises to schedule, clamped to [1, total_phases].

    Source of truth is ``plan.current_phase_number`` — the MANUALLY-controlled
    phase that advance_phase / regress_phase and the doctor "unlock next phase"
    action set, and that ``plan_slicer`` already uses for visibility. It was
    previously DERIVED from the calendar (days_elapsed // weeks_per_phase), which
    ignored manual advance/regress: a regressed patient still got the harder
    calendar phase, and ``regenerate_after_phase_change`` did not actually
    regenerate "under the new phase" as its docstring states. Aligning with
    current_phase_number makes task generation consistent with visibility.
    ``target_date`` is retained in the signature for call-site compatibility.
    """
    total_phases = plan.total_phases or 3
    current = plan.current_phase_number or 1
    return max(1, min(total_phases, current))


# Ongoing daily-task generation follows the SAME definition the execution gate
# uses, rather than a third opinion.
#
# This read `("approved", "active")`, which was wrong in both directions at
# once: it EXCLUDED `delivered` -- the status the v2 pipeline actually ends at --
# so daily tasks stopped permanently when the days materialised at delivery ran
# out; and it INCLUDED `approved`, so a plan the doctor had approved but never
# delivered seeded the patient's task feed before the patient was ever meant to
# see it.
from app.domain.plan.lifecycle import EXECUTABLE_STATUSES as _EXECUTABLE_STATUSES
from app.services.adherence import current_streak, day_records

_EXECUTABLE_STATUS_VALUES = sorted(s.value for s in _EXECUTABLE_STATUSES)


class TaskSchedulerService:
    """Advanced task scheduler with phase/schedule/ramp-up awareness."""

    FREQUENCY_MAP = {
        "daily": lambda d: True,
        "2x_daily": lambda d: True,
        "alternate_days": lambda d: d.toordinal() % 2 == 0,
        "every_other_day": lambda d: d.toordinal() % 2 == 0,
        "weekdays": lambda d: d.weekday() < 5,
        "mon_wed_fri": lambda d: d.weekday() in [0, 2, 4],
        "3x_weekly": lambda d: d.weekday() in [0, 2, 4],
        "tue_thu_sat": lambda d: d.weekday() in [1, 3, 5],
        "2x_weekly": lambda d: d.weekday() in [1, 4],
        "weekly": lambda d: d.weekday() == 0,
    }

    # Time-of-day slots for daily schedule
    TIME_SLOTS = {
        "ROM": "morning",
        "stretching": "morning",
        "breathing": "morning",
        "balance": "afternoon",
        "strengthening": "afternoon",
        "functional": "afternoon",
        "cardio": "afternoon",
        "walking": "evening",
        "gait": "evening",
        "cool_down": "evening",
    }

    def __init__(self, db: Session):
        self.db = db

    # ================================================================
    # PUBLIC: Generate on approval (immediate, first week)
    # ================================================================

    def generate_on_approval(self, plan_id: int, *, commit: bool = True) -> Dict[str, Any]:
        """Generate the first task window, optionally inside the caller's transaction."""
        plan = self.db.query(RehabPlan).filter(RehabPlan.id == plan_id).first()
        if not plan:
            return {"error": "Plan not found", "tasks_created": 0}

        start_date = clinic_today()
        if plan.actual_start_date:
            sd = plan.actual_start_date
            start_date = sd.date() if isinstance(sd, datetime) else sd
        elif plan.planned_start_date:
            sd = plan.planned_start_date
            start_date = sd.date() if isinstance(sd, datetime) else sd

        total_created = 0
        days_ahead = 7

        for day_offset in range(days_ahead):
            target = start_date + timedelta(days=day_offset)
            if target < clinic_today():
                continue
            created, _ = self._generate_for_plan(plan, target, commit=commit)
            total_created += created

        logger.info(
            f"[TaskScheduler] Approval: Plan {plan_id} → {total_created} tasks for {days_ahead} days"
        )
        if not commit:
            self.db.flush()
        return {
            "plan_id": plan_id,
            "patient_id": plan.patient_id,
            "start_date": start_date.isoformat(),
            "days_generated": days_ahead,
            "tasks_created": total_created,
        }

    # ================================================================
    # PUBLIC: Regenerate future tasks after a phase change
    # ================================================================

    def _version_lineage_ids(self, plan_id: int) -> list[int]:
        """Every plan id in the same version lineage as *plan_id*.

        Walks `parent_plan_id` up to the root and then collects the whole tree
        below it, so a v1.0 -> v1.1 -> v1.2 chain retires correctly regardless of
        which member is being activated. Bounded by a visited set: a
        self-referential or cyclic `parent_plan_id` row must not spin here.
        """
        root = plan_id
        seen: set[int] = set()
        while root is not None and root not in seen:
            seen.add(root)
            parent = self.db.query(RehabPlan.parent_plan_id).filter(RehabPlan.id == root).scalar()
            if parent is None:
                break
            root = int(parent)

        lineage: set[int] = {root}
        frontier = [root]
        while frontier:
            children = [
                int(row[0])
                for row in self.db.query(RehabPlan.id)
                .filter(RehabPlan.parent_plan_id.in_(frontier))
                .all()
            ]
            frontier = [c for c in children if c not in lineage]
            lineage.update(frontier)
        lineage.add(plan_id)
        return sorted(lineage)

    def retire_superseded_pending_tasks(self, *, patient_id: int, keep_plan_id: int) -> int:
        """Remove FUTURE PENDING tasks belonging to any other plan for a patient.

        When a doctor activates a new plan version, the superseded version's
        future tasks were left in place, and `get_or_generate_today_tasks`
        queries by `patient_id + scheduled_date` with NO plan filter. The patient
        therefore received the UNION of the old and the new prescription --
        including any exercise the new version REMOVED, which is the case that
        matters: a version is most often cut because something became
        contraindicated.

        The B-16 note on the activation path names this exact scenario and only
        ever ADDED tasks for the new version; nothing retired the old ones.

        Deletion is deliberately narrow, matching `regenerate_after_phase_change`:
        only `pending` rows dated today or later. Completed, skipped and flagged
        rows are history and adherence evidence, and are never touched -- and a
        task the patient has already done is not undone by a re-version.
        """
        today = clinic_today()

        # RETIRE THE SUPERSEDED VERSION, NOT EVERY OTHER PLAN.
        #
        # This filtered on `plan_id != keep_plan_id` -- "any other plan for this
        # patient". That is wrong whenever a patient legitimately has two live
        # plans, which the product explicitly supports:
        # `MAX_PLANS_PER_PATIENT` defaults to 2 (core/config.py).
        #
        # Proven against the real service: activating a knee plan deleted all 5
        # future pending tasks of a concurrently ACTIVE cardiac-rehab plan.
        # Recovery is impossible -- `get_or_generate_today_tasks` only
        # regenerates a day that has ZERO tasks, and `generate_tasks_for_date`
        # picks the patient's plan with `.first()`. The other plan's
        # prescription is gone, silently, and the patient simply stops doing it.
        #
        # Only this plan's OWN lineage is superseded by activating it: its
        # ancestors and descendants through `parent_plan_id`. A different plan
        # treating a different problem is not superseded by anything.
        # LINEAGE, WITH AN HONEST FALLBACK.
        #
        # Scoping to the version lineage is right, and it was INERT: `plan_writer`
        # never wrote `parent_plan_id`, so every v2 plan was lineage-orphaned,
        # `lineage_ids` collapsed to `[keep_plan_id]`, and the filter
        # `plan_id.in_(lineage_ids) AND plan_id != keep_plan_id` matched nothing
        # -- restoring the very defect it was written to fix. Proven by probe:
        # two NULL-parent plans, 3 future tasks on the superseded one, removed=0.
        #
        # The root is fixed where it belongs: delivery now RECORDS the lineage it
        # already knew (plan_writer, at supersede time). This fallback covers the
        # plans delivered BEFORE that, which will never gain a parent link.
        #
        # It is safe because only ONE plan can be current per (patient, clinic) --
        # the partial unique index guarantees it -- so a plan that is NOT the
        # incoming one and is NOT current is a superseded predecessor, never a
        # concurrently live plan treating a different problem. That is exactly
        # the distinction the first attempt got wrong by deleting "any other
        # plan".
        lineage_ids = self._version_lineage_ids(keep_plan_id)
        superseded_ids = [
            int(row[0])
            for row in self.db.query(RehabPlan.id)
            .filter(
                RehabPlan.patient_id == patient_id,
                RehabPlan.id != keep_plan_id,
                RehabPlan.is_current_version.is_(False),
            )
            .all()
        ]
        lineage_ids = sorted(set(lineage_ids) | set(superseded_ids))
        removed = (
            self.db.query(DailyTask)
            .filter(
                DailyTask.patient_id == patient_id,
                DailyTask.plan_id.in_(lineage_ids),
                DailyTask.plan_id != keep_plan_id,
                DailyTask.status == "pending",
                DailyTask.scheduled_date >= today,
            )
            .delete(synchronize_session=False)
        )
        if removed:
            logger.info(
                "retired_superseded_pending_tasks patient_id=%s keep_plan_id=%s removed=%s",
                patient_id,
                keep_plan_id,
                removed,
            )
        return int(removed or 0)

    def regenerate_after_phase_change(self, plan_id: int) -> Dict[str, Any]:
        """Called after advance_phase / regress_phase.

        The plan's current_phase_number has changed, which means the upcoming
        exercise set differs from the phase that was active when the pending
        tasks were generated. We wipe pending/future tasks (leaving history
        intact) and regenerate the next 7 days under the new phase.

        Historical rows (``status`` in completed/skipped/flagged/etc.) are
        preserved for adherence analytics and audit.
        """
        plan = self.db.query(RehabPlan).filter(RehabPlan.id == plan_id).first()
        if not plan:
            return {"error": "Plan not found", "tasks_created": 0, "tasks_deleted": 0}

        today = clinic_today()

        # Wipe pending tasks that belong to the (now-stale) phase.
        deleted = (
            self.db.query(DailyTask)
            .filter(
                DailyTask.plan_id == plan_id,
                DailyTask.status == "pending",
                DailyTask.scheduled_date >= today,
            )
            .delete(synchronize_session=False)
        )
        # Regenerate the next 7 days at the new phase.
        total_created = 0
        for day_offset in range(7):
            target = today + timedelta(days=day_offset)
            created, _ = self._generate_for_plan(plan, target, commit=False)
            total_created += created

        # The phase mutation, stale-task deletion, and replacement tasks belong
        # to the caller's transaction.  Flush detects persistence failures while
        # still allowing the endpoint to roll the entire phase change back.
        self.db.flush()

        logger.info(
            f"[TaskScheduler] Phase change: Plan {plan_id} → deleted {deleted} "
            f"pending tasks, regenerated {total_created} for next 7 days"
        )
        return {
            "plan_id": plan_id,
            "patient_id": plan.patient_id,
            "tasks_deleted": deleted,
            "tasks_created": total_created,
        }

    def reschedule_from_start(self, plan_id: int) -> Dict[str, Any]:
        """Move the pending schedule to the patient's chosen start date.

        Deletes `pending` tasks dated today or later (history is never touched)
        and regenerates 7 days from the later of today and the start date.
        """
        plan = self.db.query(RehabPlan).filter(RehabPlan.id == plan_id).first()
        if not plan:
            return {"error": "Plan not found", "tasks_created": 0, "tasks_deleted": 0}

        today = clinic_today()
        first = max(today, clinic_date_of(plan.planned_start_date)) if plan.planned_start_date else today
        deleted = (
            self.db.query(DailyTask)
            .filter(
                DailyTask.plan_id == plan_id,
                DailyTask.status == "pending",
                DailyTask.scheduled_date >= today,
            )
            .delete(synchronize_session=False)
        )
        created = 0
        for day_offset in range(7):
            n, _ = self._generate_for_plan(plan, first + timedelta(days=day_offset), commit=False)
            created += n
        self.db.flush()
        return {
            "plan_id": plan_id,
            "tasks_deleted": deleted,
            "tasks_created": created,
            "first_task_date": first.isoformat(),
        }

    # ================================================================
    # PUBLIC: Generate for a specific date (cron or lazy-load)
    # ================================================================

    def generate_tasks_for_date(self, target_date: date = None, patient_id: int = None) -> dict:
        target_date = target_date or clinic_today()
        summary = {
            "date": target_date.isoformat(),
            "patients_processed": 0,
            "tasks_created": 0,
            "errors": [],
        }

        query = self.db.query(Patient).join(
            RehabPlan,
            and_(
                RehabPlan.patient_id == Patient.id,
                RehabPlan.is_approved == True,
                RehabPlan.is_current_version == True,
                RehabPlan.status.in_(_EXECUTABLE_STATUS_VALUES),
            ),
        )
        if patient_id:
            query = query.filter(Patient.id == patient_id)

        for patient in query.all():
            try:
                plan = (
                    self.db.query(RehabPlan)
                    .filter(
                        RehabPlan.patient_id == patient.id,
                        RehabPlan.is_approved == True,
                        RehabPlan.is_current_version == True,
                        RehabPlan.status.in_(_EXECUTABLE_STATUS_VALUES),
                    )
                    .first()
                )
                if not plan:
                    continue
                created, _ = self._generate_for_plan(plan, target_date)
                summary["patients_processed"] += 1
                summary["tasks_created"] += created
            except Exception as e:
                summary["errors"].append({"patient_id": patient.id, "error": str(e)})

        return summary

    # ================================================================
    # PRIVATE: Core generation logic
    # ================================================================

    def _generate_for_plan(
        self, plan: RehabPlan, target_date: date, *, commit: bool = True
    ) -> Tuple[int, int]:
        """Generate tasks for a specific plan and date."""
        # The patient chose a later start: nothing is scheduled before it.
        if plan.planned_start_date and target_date < clinic_date_of(plan.planned_start_date):
            return 0, 0
        # Skip if tasks already exist
        existing = (
            self.db.query(DailyTask)
            .filter(
                DailyTask.patient_id == plan.patient_id,
                DailyTask.plan_id == plan.id,
                DailyTask.scheduled_date == target_date,
            )
            .count()
        )
        if existing > 0:
            return 0, existing

        # Get current phase exercises
        exercises = self._get_phase_exercises(plan, target_date)
        if not exercises:
            # Fallback: all active exercises
            exercises = (
                self.db.query(PlanExercise)
                .filter(PlanExercise.plan_id == plan.id, PlanExercise.is_active == True)
                .order_by(PlanExercise.sort_order)
                .all()
            )

        # Calculate ramp-up
        ramp_up_factor = self._get_ramp_up_factor(plan, target_date)

        created = 0
        for ex in exercises:
            if not self._should_schedule(ex, target_date):
                continue

            # A DOSE THE DOCTOR DID NOT PRESCRIBE IS NOT INVENTED HERE.
            #
            # This read `(ex.sets or 3)` and `(ex.reps or 10)`, so an exercise
            # prescribed by DURATION -- "walk 12 minutes", a stretch held to
            # time, anything where sets and reps are deliberately absent --
            # reached the patient as "3 x 10". That is a fabricated
            # prescription, presented in the same place and the same style as a
            # real one, and neither the patient nor the doctor can tell it was
            # invented by a scheduler default.
            #
            # Absent stays absent. The ramp-up still applies to a dose that
            # WAS prescribed, and `max(1, ...)` still keeps a ramped dose from
            # rounding down to zero.
            sets = max(1, int(ex.sets * ramp_up_factor)) if ex.sets is not None else None
            reps = max(1, int(ex.reps * ramp_up_factor)) if ex.reps is not None else None

            task = DailyTask(
                patient_id=plan.patient_id,
                clinic_id=plan.clinic_id,
                plan_id=plan.id,
                plan_exercise_id=ex.id,
                scheduled_date=target_date,
                exercise_name=ex.exercise_name,
                exercise_description=ex.exercise_description,
                prescribed_sets=sets,
                prescribed_reps=reps,
                prescribed_hold_seconds=ex.hold_seconds,
                prescribed_duration_minutes=ex.duration_minutes,
                exercise_video_url=ex.video_url,
                exercise_thumbnail_url=ex.thumbnail_url,
                video_source=ex.video_source,
                video_evidence_level=ex.video_evidence_level,
                stop_if_pain_exceeds=ex.stop_if_pain_exceeds,
                precautions=ex.precautions,
                contraindications=ex.contraindications,
                status="pending",
            )
            self.db.add(task)
            created += 1

        if created > 0:
            if commit:
                self.db.commit()
            else:
                self.db.flush()
            logger.info(
                f"[TaskScheduler] {target_date}: Patient {plan.patient_id} → {created} tasks"
                f" (ramp-up: {ramp_up_factor:.0%})"
            )

        return created, 0

    def _get_phase_exercises(self, plan: RehabPlan, target_date: date) -> List[PlanExercise]:
        """Get exercises for the plan's current phase."""
        current_phase_num = _effective_phase_number(plan, target_date)

        # Get exercises for this phase (by sort_order range). The approval writer
        # stores sort_order = phase_number * 100 + i, so phase N owns exactly
        # [N*100, N*100+99]; starting at (N-1)*100 pulled in the previous phase.
        phase_start = current_phase_num * 100
        phase_end = current_phase_num * 100 + 99

        exercises = (
            self.db.query(PlanExercise)
            .filter(
                PlanExercise.plan_id == plan.id,
                PlanExercise.is_active == True,
                PlanExercise.sort_order >= phase_start,
                PlanExercise.sort_order <= phase_end,
            )
            .order_by(PlanExercise.sort_order)
            .all()
        )

        return exercises

    def _get_ramp_up_factor(self, plan: RehabPlan, target_date: date) -> float:
        """Calculate ramp-up intensity factor (0.5 → 1.0 over first N days)."""
        if not getattr(plan, "ramp_up_enabled", False):
            return 1.0

        start = plan.actual_start_date or plan.planned_start_date or plan.created_at
        if isinstance(start, datetime):
            start = start.date()

        days_since = (target_date - start).days
        ramp_days = getattr(plan, "ramp_up_days", 3) or 3

        if days_since >= ramp_days:
            return 1.0

        # Linear ramp: 50% on day 0, increasing to 100% by ramp_days
        return 0.5 + (0.5 * days_since / ramp_days)

    def _get_time_slot(self, exercise: PlanExercise) -> str:
        """Assign morning/afternoon/evening based on exercise category."""
        category = (exercise.target_area or "").lower()
        name = (exercise.exercise_name or "").lower()

        for keyword, slot in self.TIME_SLOTS.items():
            if keyword in category or keyword in name:
                return slot
        return "morning"  # Default

    def _should_schedule(self, exercise: PlanExercise, target_date: date) -> bool:
        """Decide if an exercise runs on `target_date`.

        Scheduling truth is the STRUCTURED `days_per_week` (1-7). The localized
        free-text `frequency` label is only a fallback for legacy rows and is
        parsed deterministically across uz/ru/en — never used as a raw token that
        silently defaults weekly-dosed exercises to daily (the prior bug).
        """
        from app.services.exercise_schedule import (
            clamp_days_per_week,
            parse_days_per_week,
            weekdays_for_days_per_week,
        )

        dpw = clamp_days_per_week(getattr(exercise, "days_per_week", None))
        if dpw is None:
            dpw = parse_days_per_week(getattr(exercise, "frequency", None))
        if dpw is None:
            # Genuinely unparseable: surface it (never silently over-schedule) and
            # fall back to daily so the patient is not left with zero tasks.
            logger.warning(
                "[TaskScheduler] unparseable exercise frequency %r "
                "(exercise_id=%s, name=%r) — defaulting to daily; "
                "the generation layer must emit days_per_week.",
                getattr(exercise, "frequency", None),
                getattr(exercise, "exercise_id", getattr(exercise, "id", "?")),
                getattr(exercise, "exercise_name", "?"),
            )
            dpw = 7

        return target_date.weekday() in weekdays_for_days_per_week(dpw)

    # ================================================================
    # ADAPTIVE: Adjust tasks based on patient feedback history
    # ================================================================

    def apply_adaptive_adjustments(
        self, patient_id: int, plan_id: int, target_date: date
    ) -> Dict[str, Any]:
        """Fail closed until a clinician-approved adjustment policy is persisted.

        Patient feedback remains available for clinician review, but application-owned
        pain, adherence, difficulty, lookback, and dose rules must never rewrite an
        approved prescription.
        """
        return {"adjusted": 0, "skipped": 0, "progressed": 0, "reason": None}

    # ================================================================
    # PUBLIC: Streak & adherence tracking
    # ================================================================

    def get_patient_streak(self, patient_id: int, clinic_id: int) -> Dict[str, Any]:
        """Calculate current exercise streak and adherence stats.

        The streak comes from `app/services/adherence.py`, which is also what
        `/api/patient/results` and `/api/patient/progress` read, because this
        method and the Natija screen used to return different numbers for the
        same patient in the same second.

        `clinic_id` is required rather than optional: this walked `patient_id`
        alone, so a patient enrolled at two clinics had both clinics' work
        counted into one streak and one adherence rate.
        """
        today = clinic_today()
        records = day_records(self.db, patient_id, clinic_id, until=today)
        streak = current_streak(records, today=today)

        def _window(days: int) -> Tuple[int, int]:
            since = today - timedelta(days=days)
            # `< today`, as before: a day still in progress is not yet a miss.
            window = [r for r in records if since <= r.date < today]
            return sum(r.done for r in window), sum(r.scheduled for r in window)

        completed_week, total_week = _window(7)
        completed_month, total_month = _window(30)
        adherence_7d = (completed_week / total_week * 100) if total_week else 0
        adherence_30d = (completed_month / total_month * 100) if total_month else 0

        return {
            "current_streak": streak,
            "adherence_7d": round(adherence_7d, 1),
            "adherence_30d": round(adherence_30d, 1),
            "total_completed_7d": completed_week,
            "total_tasks_7d": total_week,
        }


# ================================================================
# Public helper functions
# ================================================================


def get_or_generate_today_tasks(db: Session, patient_id: int) -> List[DailyTask]:
    """Get today's tasks, generating approved-plan snapshots when needed."""
    today = clinic_today()
    tasks = (
        db.query(DailyTask)
        .filter(DailyTask.patient_id == patient_id, DailyTask.scheduled_date == today)
        .all()
    )

    scheduler = TaskSchedulerService(db)

    if not tasks:
        scheduler.generate_tasks_for_date(today, patient_id)
        tasks = (
            db.query(DailyTask)
            .filter(DailyTask.patient_id == patient_id, DailyTask.scheduled_date == today)
            .all()
        )

    return tasks


def generate_week_ahead(db: Session, patient_id: int) -> Dict[str, Any]:
    """Pre-generate tasks for the next 7 days."""
    scheduler = TaskSchedulerService(db)
    total = 0
    for offset in range(7):
        target = clinic_today() + timedelta(days=offset)
        result = scheduler.generate_tasks_for_date(target, patient_id)
        total += result["tasks_created"]
    return {"patient_id": patient_id, "tasks_created": total, "days": 7}
