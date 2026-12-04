"""
Plan Slicer Service
===================
Core algorithm: takes full plan + visibility rules → returns patient-safe slice.
Patient NEVER sees the full plan. This is the enforcement layer.

Architecture:
  Full Plan (DB) → PlanSlicer → Patient Slice (API response)

  Doctor sees: everything
  Patient sees: today + preview window + locked placeholders
"""

from datetime import date, datetime, time, timedelta
from app.core.clinic_time import CLINIC_TZ, clinic_now, clinic_today
from typing import Dict, Any
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.models.rehab_plan import RehabPlan
from app.models.daily_task import DailyTask
from app.models.plan_visibility import PlanVisibilityRule

# Product rule: the patient is only ever shown a SHORT near-term horizon of their
# plan. A long plan (e.g. 8 months) laid out in full overwhelms the patient and they
# disengage; the whole plan stays server-side (doctor-visible, delivered
# progressively). This is a HARD ceiling on every patient-facing day window — it is
# the smallest of (client request, doctor-configured preview_days, this constant), so
# neither a modified client nor a doctor setting can widen it. To change the horizon,
# change this one value.
PATIENT_MAX_VISIBLE_DAYS = 3

# When the patient misses days, the window does NOT silently roll past them: it
# recalls the earliest unfinished (missed/pending) past day so the patient resumes
# "in logical sequence" and catches up rather than losing the work. The recall is
# bounded to a recent backlog — a patient who has lapsed for longer than this is a
# clinical decision for the assigned doctor (who is alerted by the adherence
# detector and can re-anchor the plan), not an ever-growing pile of stale days the
# patient must grind through. Tunable in one place.
MISSED_RECALL_LOOKBACK_DAYS = 14


# Phase labels for the mobile phase list, per reader language. Unknown -> en.
_PHASE_COPY = {
    "en": {
        "completed": "Phase {n} — Completed",
        "active": "Phase {n} — In progress",
        "locked": "Phase {n} — Locked",
        "locked_message": "Opens after your doctor reviews your progress.",
    },
    "ru": {
        "completed": "Этап {n} — завершён",
        "active": "Этап {n} — в процессе",
        "locked": "Этап {n} — закрыт",
        "locked_message": "Откроется после того, как врач оценит ваш прогресс.",
    },
    "uz": {
        "completed": "{n}-bosqich — yakunlangan",
        "active": "{n}-bosqich — davom etmoqda",
        "locked": "{n}-bosqich — yopiq",
        "locked_message": "Shifokoringiz natijalaringizni koʻrib chiqqandan keyin ochiladi.",
    },
    "uz-cyrl": {
        "completed": "{n}-босқич — якунланган",
        "active": "{n}-босқич — давом этмоқда",
        "locked": "{n}-босқич — ёпиқ",
        "locked_message": "Шифокорингиз натижаларингизни кўриб чиққандан кейин очилади.",
    },
}


def _today_progress(*, total: int, completed: int) -> Dict[str, Any]:
    """Today's progress. A day with nothing scheduled has no completion percentage.

    It returned 0, which a client renders as "0% complete" for a day that had no
    task to complete.
    """
    return {
        "total": total,
        "completed": completed,
        "percentage": round(completed / total * 100) if total > 0 else None,
    }


def _rest_message_fields(visibility) -> Dict[str, Any]:
    """The rest-day message and whether a clinician wrote it.

    `rest_day_message` falls back to the column's English default
    ("Recovery day - rest is part of healing", plan_visibility.py). That default
    is not authored content: a client must say "rest day" in the reader's own
    language instead of showing it. A message a clinician set is clinical
    content and is shown as written. `rest_message` itself is unchanged for
    existing clients; `rest_message_authored` is the fact a client needs.
    """
    message = visibility.rest_day_message if visibility else None
    default = PlanVisibilityRule.__table__.c.rest_day_message.default
    default_text = getattr(default, "arg", None) if default is not None else None
    authored = bool(message and message.strip() and message != default_text)
    return {"rest_message": message, "rest_message_authored": authored}


def _pause_reason_code(plan) -> str | None:
    """The patient's pause reason as a code a client can name, or None."""
    # Imported here, not beside RehabPlan above: that import line is rewritten by the
    # engine's host-integration/superseded-plan-not-executable.patch, which must keep
    # applying byte-for-byte when the full backend is assembled.
    from app.models.rehab_plan import PATIENT_PAUSE_REASONS

    reason = getattr(plan, "pause_reason", None)
    return reason if reason in PATIENT_PAUSE_REASONS else None


class PlanSlicer:
    """
    Computes the patient-visible slice of their rehab plan.

    Rules:
    1. Today's tasks: always visible (if plan is active)
    2. Preview window: next N days (doctor-configured, default 7)
    3. Locked phases: show milestone placeholder, not content
    4. Red flag lock: auto-pause progression
    5. Rest days: shown as recovery, not empty
    """

    def __init__(self, db: Session):
        self.db = db

    def get_patient_today(self, patient_id: int) -> Dict[str, Any]:
        """Get ONLY today's tasks for the patient. No future, no past."""
        today = clinic_today()
        plan, visibility = self._get_active_plan_and_rules(patient_id)

        # `message` and `ramp_up_note` below are English sentences kept for
        # existing clients (the mobile app reads this router). A client that
        # speaks the reader's language builds its copy from the structured
        # fields beside them: `message_code`, `pause_reason_code`,
        # `rest_message_authored`, `ramp_up_day`/`ramp_up_total` and
        # `safety_alerts`.
        if not plan:
            return {"has_plan": False, "message_code": "no_active_plan", "message": "No active plan found"}

        if plan.status == "paused":
            return {
                "has_plan": True,
                "plan_id": plan.id,
                "plan_status": plan.status,
                "is_paused": True,
                "pause_reason": plan.pause_reason,
                "pause_reason_code": _pause_reason_code(plan),
                "message_code": "plan_paused",
                "message": "Your plan is paused. Take the time you need.",
                "tasks": [],
            }

        # FIX-31-#25: Vitals/labs recalibration before releasing today's tasks.
        # Checks if any recent vitals or symptom reports trigger a safety hold.
        # Previously: no automatic recheck before releasing the next block.
        _safety_hold = self.get_execution_hold(patient_id, plan)
        latest_safety_review = self._latest_safety_review(patient_id, plan.id)

        tasks = self._get_tasks_for_date(patient_id, plan.id, today)

        # Calculate ramp-up adjustment
        ramp_up_active = False
        ramp_up_day = 0
        # One length for the check, the total and the note: a NULL ramp_up_days
        # used to gate on 3 days while reporting a total of None ("Day 1 of None").
        ramp_up_days = plan.ramp_up_days or 3
        if plan.ramp_up_enabled and plan.actual_start_date:
            start = (
                plan.actual_start_date.date()
                if isinstance(plan.actual_start_date, datetime)
                else plan.actual_start_date
            )
            days_since_start = (today - start).days
            if days_since_start < ramp_up_days:
                ramp_up_active = True
                ramp_up_day = days_since_start + 1

        # Progress for today
        total = len(tasks)
        completed = sum(1 for t in tasks if t.status == "completed")

        return {
            "has_plan": True,
            "plan_id": plan.id,
            "plan_status": plan.status,
            "is_paused": False,
            "date": today.isoformat(),
            "day_type": "rest" if total == 0 else "exercise",
            **(
                _rest_message_fields(visibility)
                if total == 0
                else {"rest_message": None, "rest_message_authored": False}
            ),
            "ramp_up_active": ramp_up_active,
            "ramp_up_day": ramp_up_day,
            "ramp_up_total": ramp_up_days if ramp_up_active else 0,
            "ramp_up_note": f"Day {ramp_up_day} of {ramp_up_days}: reduced intensity"
            if ramp_up_active
            else None,
            # FIX-31-#25: Vitals recalibration alerts
            "safety_hold": _safety_hold.get("hold", False) if _safety_hold else False,
            "safety_hold_reason": _safety_hold.get("reason")
            if _safety_hold and _safety_hold.get("hold")
            else None,
            "safety_alerts": _safety_hold.get("alerts", []) if _safety_hold else [],
            "safety_review_update": latest_safety_review,
            "progress": _today_progress(total=total, completed=completed),
            "tasks": self._serialize_tasks(tasks)
            if not (_safety_hold and _safety_hold.get("hold"))
            else [],
        }

    def get_mobile_daily_plan(
        self,
        patient_id: int,
        *,
        now: datetime | None = None,
    ) -> Dict[str, Any]:
        """Calendar-day plan for the merged mobile Today/My Plan screen.

        Before 20:00 only today is visible. From 20:00 tomorrow is added, and
        at 23:59 the ending day is removed. This deliberately does not inherit
        the legacy rolling window's completion roll-forward or missed-day recall.
        """
        local_now = (now or clinic_now()).astimezone(CLINIC_TZ)
        today = local_now.date()
        wall_time = local_now.time().replace(tzinfo=None)
        tomorrow = today + timedelta(days=1)

        if wall_time >= time(23, 59):
            visible_dates = [tomorrow]
        elif wall_time >= time(20):
            visible_dates = [today, tomorrow]
        else:
            visible_dates = [today]

        plan, visibility = self._get_active_plan_and_rules(patient_id)
        base = {
            "has_plan": bool(plan),
            "plan_id": plan.id if plan else None,
            "plan_status": plan.status if plan else None,
            "is_paused": bool(plan and plan.status == "paused"),
            "pause_reason": getattr(plan, "pause_reason", None) if plan else None,
            "pause_reason_code": _pause_reason_code(plan) if plan else None,
            "window_days": 0,
            "max_window_days": 2,
            "safety_hold": False,
            "timezone": str(CLINIC_TZ),
            "server_local_time": local_now.isoformat(),
            "next_day_visible": tomorrow in visible_dates,
            "days": [],
        }
        if not plan or plan.status == "paused":
            return base

        safety = self.get_execution_hold(patient_id, plan)
        held = bool(safety and safety.get("hold"))
        days = []
        for index, target_date in enumerate(visible_dates):
            tasks = self._get_tasks_for_date(patient_id, plan.id, target_date)
            completed = sum(1 for task in tasks if task.status == "completed")
            suppress = held and index == 0
            day = {
                "date": target_date.isoformat(),
                "day_offset": (target_date - today).days,
                "is_today": target_date == today,
                "is_current": index == 0,
                "is_overdue": False,
                "day_type": "rest" if not tasks else "exercise",
                "task_count": len(tasks),
                "progress": {
                    "total": len(tasks),
                    "completed": completed,
                    "percentage": round(completed / len(tasks) * 100) if tasks else 0,
                },
                "tasks": [] if suppress else [self._serialize_task(task) for task in tasks],
            }
            if not tasks and visibility and visibility.show_rest_days:
                day.update(_rest_message_fields(visibility))
            if suppress:
                day["safety_hold"] = True
                day["safety_hold_reason"] = safety.get("reason")
                day["safety_alerts"] = safety.get("alerts", [])
            days.append(day)

        return {
            **base,
            "window_days": len(days),
            "safety_hold": held,
            "days": days,
        }

    def get_patient_preview(self, patient_id: int, days: int = 7) -> Dict[str, Any]:
        """Get the next N days preview. Respects visibility rules."""
        today = clinic_today()
        plan, visibility = self._get_active_plan_and_rules(patient_id)

        if not plan:
            return {"has_plan": False, "days": []}

        # Enforce doctor-configured preview window, hard-capped to the patient
        # horizon. This preview EXCLUDES today (offsets start at 1), so to stay
        # within the same PATIENT_MAX_VISIBLE_DAYS calendar horizon as
        # get_patient_window (which includes today), it shows at most MAX-1 days.
        # `or 7` covers preview_days being NULL, not just the row being absent:
        # the column is Column(Integer, default=7) -- a Python-side default applied
        # on ORM insert, with no server_default and no nullable=False -- so any row
        # written outside the ORM stores NULL. A None here reached min() and raised
        # "'<' not supported between instances of 'NoneType' and 'int'", 500ing the
        # patient's dashboard. 0 is not a meaningful preview window either, so
        # falling back for both None and 0 is correct.
        max_days = (visibility.preview_days if visibility else None) or 7
        actual_days = max(0, min(days, max_days, PATIENT_MAX_VISIBLE_DAYS - 1))

        preview = []
        for offset in range(1, actual_days + 1):
            target_date = today + timedelta(days=offset)
            tasks = self._get_tasks_for_date(patient_id, plan.id, target_date)

            day_info = {
                "date": target_date.isoformat(),
                "day_offset": offset,
                "day_type": "rest" if len(tasks) == 0 else "exercise",
                "task_count": len(tasks),
                "tasks": [self._serialize_task_preview(t) for t in tasks],  # Limited info
            }

            if len(tasks) == 0 and visibility and visibility.show_rest_days:
                day_info.update(_rest_message_fields(visibility))

            preview.append(day_info)

        return {
            "has_plan": True,
            "preview_days": actual_days,
            "max_preview_days": max_days,
            "days": preview,
        }

    def get_patient_window(self, patient_id: int, days: int = 3) -> Dict[str, Any]:
        """Full-detail rolling window: today + the next (days-1) days.

        Unlike get_patient_preview (which deliberately strips sets/reps/video for
        future days), this returns FULL task detail for every day in the window so
        the patient can see all exercises, sets and reps for the visible days. The
        window is still bounded: it never exceeds the doctor-configured
        ``preview_days`` and is hard-capped by the caller. Day 0 is today and
        carries the same vitals/labs safety-hold and progress that
        ``get_patient_today`` applies; future days show the planned tasks.

        Shape mirrors get_patient_preview ({has_plan, window_days, days:[...]})
        with each day's ``tasks`` serialized in full via ``_serialize_task``.
        """
        today = clinic_today()
        plan, visibility = self._get_active_plan_and_rules(patient_id)

        if not plan:
            return {"has_plan": False, "days": []}

        if plan.status == "paused":
            return {
                "has_plan": True,
                "plan_id": plan.id,
                "plan_status": plan.status,
                "is_paused": True,
                "pause_reason": getattr(plan, "pause_reason", None),
                "pause_reason_code": _pause_reason_code(plan),
                "window_days": 0,
                "days": [],
            }

        # Honor the doctor-configured window, but NEVER exceed the hard patient
        # horizon (PATIENT_MAX_VISIBLE_DAYS): the smallest of request / doctor
        # preview / product cap wins, so the patient sees only the near term.
        # See get_patient_preview: `or 7` guards a NULL preview_days, which is
        # reachable for any row not created through the ORM and which crashed this
        # endpoint (the patient dashboard's primary view) with a TypeError in min().
        max_days = (visibility.preview_days if visibility else None) or 7
        actual_days = max(1, min(days, max_days, PATIENT_MAX_VISIBLE_DAYS))

        # Vitals/labs recalibration hold applies to the current day only.
        _safety_hold = self.get_execution_hold(patient_id, plan)
        today_held = bool(_safety_hold and _safety_hold.get("hold"))

        # The window anchors on the patient's earliest UNFINISHED day, not the raw
        # calendar day, so completing days rolls it forward AND missing days is not
        # silently skipped:
        #
        #   1. RECALL (backward): if the patient has an unfinished (missed/pending)
        #      day in the recent past, the window opens on the OLDEST such day so
        #      they resume "in logical sequence" and catch up. Bounded to
        #      MISSED_RECALL_LOOKBACK_DAYS — an older lapse is the assigned doctor's
        #      call (they are alerted and can re-anchor), not an endless backlog.
        #   2. ROLL-FORWARD (from today): with nothing to catch up on, advance past
        #      leading days whose tasks are ALL completed, stopping at the first
        #      incomplete day OR a rest day — so finishing today reveals the next
        #      day. Bounded so a fully-completed plan can never loop.
        #
        # In both cases the window opens on the single day the patient should act on
        # next (the "current" day / days[0]).
        #
        # HOT PATH: this view is polled. Prefetch the whole relevant date range
        # (recall lookback + the visible window) in ONE query and bucket by date so
        # the anchor scans touch memory, not the DB — an adherent patient would
        # otherwise cost one query per looked-back day on every poll. The rare
        # far-forward tail (patient completed days beyond the prefetched range) falls
        # back to a single-date query.
        range_start = today - timedelta(days=MISSED_RECALL_LOOKBACK_DAYS)
        range_end = today + timedelta(days=actual_days - 1)
        prefetched = (
            self.db.query(DailyTask)
            .filter(
                DailyTask.patient_id == patient_id,
                DailyTask.plan_id == plan.id,
                DailyTask.scheduled_date >= range_start,
                DailyTask.scheduled_date <= range_end,
            )
            .order_by(DailyTask.id)
            .all()
        )
        by_date: Dict[date, list] = {}
        for row in prefetched:
            by_date.setdefault(row.scheduled_date, []).append(row)

        def tasks_on(d: date) -> list:
            if range_start <= d <= range_end:
                return by_date.get(d, [])
            return self._get_tasks_for_date(patient_id, plan.id, d)

        _OUTSTANDING = ("pending", "missed")
        anchor_offset = 0
        for back in range(MISSED_RECALL_LOOKBACK_DAYS, 0, -1):
            d = today - timedelta(days=back)
            d_tasks = tasks_on(d)
            if d_tasks and any(t.status in _OUTSTANDING for t in d_tasks):
                anchor_offset = -back  # oldest recent miss — recall it
                break
        else:
            # No recent backlog → roll forward past fully-completed leading days.
            fwd = 0
            while fwd < 366:
                d = today + timedelta(days=fwd)
                d_tasks = tasks_on(d)
                if d_tasks and all(t.status == "completed" for t in d_tasks):
                    fwd += 1
                else:
                    break
            anchor_offset = fwd

        window = []
        for offset in range(anchor_offset, anchor_offset + actual_days):
            target_date = today + timedelta(days=offset)
            tasks = tasks_on(target_date)
            total = len(tasks)
            completed = sum(1 for t in tasks if t.status == "completed")

            # The safety hold suppresses the patient's current actionable day — the
            # first day in the (recalled or rolled-forward) window — not a fixed
            # calendar day; the other days in the window are always shown in full.
            is_current = offset == anchor_offset
            suppress = today_held and is_current
            day_info = {
                "date": target_date.isoformat(),
                "day_offset": offset,
                "is_today": offset == 0,
                "is_current": is_current,
                "is_overdue": offset < 0,
                "day_type": "rest" if total == 0 else "exercise",
                "task_count": total,
                "progress": {
                    "total": total,
                    "completed": completed,
                    "percentage": round(completed / total * 100) if total > 0 else 0,
                },
                "tasks": [] if suppress else self._serialize_tasks(tasks),
            }
            if total == 0 and visibility and visibility.show_rest_days:
                day_info.update(_rest_message_fields(visibility))
            if suppress:
                day_info["safety_hold"] = True
                day_info["safety_hold_reason"] = _safety_hold.get("reason")
                day_info["safety_alerts"] = _safety_hold.get("alerts", [])
            window.append(day_info)

        return {
            "has_plan": True,
            "plan_id": plan.id,
            "plan_status": plan.status,
            "is_paused": False,
            "window_days": actual_days,
            "max_window_days": max_days,
            "safety_hold": today_held,
            "days": window,
        }

    def get_patient_progress_summary(self, patient_id: int) -> Dict[str, Any]:
        """Get simple progress metrics. No clinical detail exposure."""
        plan, visibility = self._get_active_plan_and_rules(patient_id)

        if not plan:
            return {"has_plan": False}

        today = clinic_today()

        # Last 7 days adherence
        week_ago = today - timedelta(days=7)
        recent_tasks = (
            self.db.query(DailyTask)
            .filter(
                DailyTask.patient_id == patient_id,
                DailyTask.plan_id == plan.id,
                DailyTask.scheduled_date >= week_ago,
                DailyTask.scheduled_date <= today,
            )
            .all()
        )

        total_recent = len(recent_tasks)
        completed_recent = sum(1 for t in recent_tasks if t.status == "completed")
        skipped_recent = sum(1 for t in recent_tasks if t.status == "skipped")

        # Pain trend (last 7 days)
        pain_scores = [t.pain_level_after for t in recent_tasks if t.pain_level_after is not None]
        avg_pain = round(sum(pain_scores) / len(pain_scores), 1) if pain_scores else None

        # Current phase info
        current_phase = plan.current_phase_number or 1
        total_phases = plan.total_phases or 3

        # Days active
        days_active = 0
        if plan.actual_start_date:
            start = (
                plan.actual_start_date.date()
                if isinstance(plan.actual_start_date, datetime)
                else plan.actual_start_date
            )
            days_active = (today - start).days - (plan.total_pause_days or 0)

        return {
            "has_plan": True,
            "days_active": max(0, days_active),
            "current_phase": current_phase,
            "total_phases": total_phases,
            "phase_label": f"Phase {current_phase} of {total_phases}",
            "weekly_adherence": {
                "total": total_recent,
                "completed": completed_recent,
                "skipped": skipped_recent,
                "percentage": round(completed_recent / total_recent * 100)
                if total_recent > 0
                else 0,
            },
            "pain_trend": {
                "average_7d": avg_pain,
                "readings_count": len(pain_scores),
            },
            "total_pause_days": plan.total_pause_days or 0,
            "schedule_shift_days": plan.schedule_shift_days or 0,
        }

    def get_locked_future(self, patient_id: int, lang: str = "en") -> Dict[str, Any]:
        """Show locked phase placeholders. No content, just milestones."""
        plan, visibility = self._get_active_plan_and_rules(patient_id)

        if not plan:
            return {"has_plan": False, "phases": []}

        current_phase = plan.current_phase_number or 1
        total_phases = plan.total_phases or 3
        copy = _PHASE_COPY.get((lang or "").lower(), _PHASE_COPY["en"])
        # The column default is English filler, not clinician-authored (see
        # _rest_message_fields): only a message a clinician set is kept as written.
        locked_default = PlanVisibilityRule.__table__.c.locked_phase_message.default
        locked_default = getattr(locked_default, "arg", None)
        authored = visibility.locked_phase_message if visibility else None
        if not (authored and authored.strip()) or authored == locked_default:
            authored = None

        phases = []
        for phase_num in range(1, total_phases + 1):
            is_current = phase_num == current_phase
            is_unlocked = (
                visibility.can_see_phase(phase_num) if visibility else phase_num <= current_phase
            )
            is_completed = phase_num < current_phase

            phase_info = {
                "phase_number": phase_num,
                "is_current": is_current,
                "is_unlocked": is_unlocked,
                "is_completed": is_completed,
            }

            if is_completed:
                phase_info["status"] = "completed"
                phase_info["label"] = copy["completed"].format(n=phase_num)
            elif is_current:
                phase_info["status"] = "active"
                phase_info["label"] = copy["active"].format(n=phase_num)
            else:
                phase_info["status"] = "locked"
                phase_info["label"] = copy["locked"].format(n=phase_num)
                phase_info["message"] = authored or copy["locked_message"]
                # NO content details for locked phases

            phases.append(phase_info)

        return {
            "has_plan": True,
            "current_phase": current_phase,
            "total_phases": total_phases,
            "phases": phases,
            "future_message": visibility.future_content_message
            if visibility
            else "Your plan adapts based on your performance",
        }

    def check_phase_unlock(self, patient_id: int) -> Dict[str, Any]:
        """Check if patient qualifies for phase unlock. Does NOT auto-unlock."""
        plan, visibility = self._get_active_plan_and_rules(patient_id)

        if not plan or not visibility:
            return {"eligible": False, "reason": "No plan or rules"}

        current_phase = plan.current_phase_number
        total_phases = plan.total_phases
        if current_phase is None or total_phases is None:
            return {"eligible": False, "reason": "Clinician phase configuration required"}
        if current_phase >= total_phases:
            return {"eligible": False, "reason": "Already on final phase"}

        # Legacy visibility rows carry generic day/adherence fields but no
        # evidence, applicability, policy version, or clinician approval. They
        # are display configuration, not executable clinical criteria.
        return {
            "eligible": False,
            "needs_doctor_approval": True,
            "reason": "Clinician review required; no approved structured phase evaluation policy is configured.",
            "current_phase": current_phase,
            "next_phase": current_phase + 1,
        }

    # =========================================================================
    # PRIVATE HELPERS
    # =========================================================================

    def _latest_safety_review(self, patient_id: int, plan_id: int) -> Dict[str, Any] | None:
        """Return the latest explicit clinician disposition for patient sync."""
        task = (
            self.db.query(DailyTask)
            .filter(
                DailyTask.patient_id == patient_id,
                DailyTask.plan_id == plan_id,
                DailyTask.red_flag_triggered.is_(True),
                DailyTask.clinician_reviewed_at.isnot(None),
                DailyTask.clinician_review_disposition.isnot(None),
            )
            .order_by(DailyTask.clinician_reviewed_at.desc(), DailyTask.id.desc())
            .first()
        )
        if not task:
            return None
        return {
            "task_id": task.id,
            "disposition": task.clinician_review_disposition,
            "reviewed_at": task.clinician_reviewed_at.isoformat(),
        }

    def get_execution_hold(self, patient_id: int, plan) -> Dict[str, Any]:
        """FIX-31-#25: Check recent vitals/symptoms before releasing today's tasks.

        Uses only the patient's own plan pain threshold and explicit task red
        flags. No vital-sign reading is interpreted: a plan carries no
        vital-sign bounds, and this slicer must not invent population
        thresholds.

        Returns: {"hold": bool, "reason": str, "alerts": [...]}
        """
        result = {"hold": False, "reason": None, "alerts": []}
        today = clinic_today()
        yesterday = today - timedelta(days=1)

        try:
            # One bounded safety read covers both yesterday's pain signals and
            # every still-unreviewed flag on the active plan. These used to be
            # separate queries on the patient-window polling path.
            safety_tasks = (
                self.db.query(DailyTask)
                .filter(
                    DailyTask.patient_id == patient_id,
                    DailyTask.plan_id == plan.id,
                    or_(
                        DailyTask.scheduled_date == yesterday,
                        and_(
                            DailyTask.red_flag_triggered.is_(True),
                            DailyTask.clinician_reviewed_at.is_(None),
                        ),
                    ),
                )
                .all()
            )
            yesterday_tasks = [task for task in safety_tasks if task.scheduled_date == yesterday]

            pain_scores = [
                t.pain_level_after
                for t in yesterday_tasks
                if t.pain_level_after is not None
                and getattr(t, "clinician_reviewed_at", None) is None
            ]
            if pain_scores:
                from app.services.safety_monitor import patient_plan_pain_threshold

                max_pain = max(pain_scores)
                pain_threshold = patient_plan_pain_threshold(self.db, patient_id)
                if pain_threshold is not None and max_pain > pain_threshold:
                    result["hold"] = True
                    result["reason"] = (
                        f"Pain exceeded this patient's approved plan threshold "
                        f"({pain_threshold}/10). "
                        "Contact your care team before continuing exercises."
                    )
                    result["alerts"].append(
                        {
                            "type": "pain_over_plan_threshold",
                            "severity": "RED",
                            "value": max_pain,
                            "threshold": pain_threshold,
                            "message": (
                                f"Pain {max_pain}/10 exceeds this patient's plan threshold "
                                f"({pain_threshold}/10)"
                            ),
                        }
                    )

            # Any unresolved flag on this active plan remains an execution hold
            # until an assigned clinician records an explicit disposition. A
            # calendar rollover must never silently clear clinical work.
            red_flag_tasks = [
                task
                for task in safety_tasks
                if task.red_flag_triggered and task.clinician_reviewed_at is None
            ]
            if red_flag_tasks:
                result["hold"] = True
                result["reason"] = (
                    f"{len(red_flag_tasks)} unresolved safety flag(s). "
                    "Your care team needs to review before you continue."
                )
                result["alerts"].append(
                    {
                        "type": "red_flag",
                        "severity": "RED",
                        "value": len(red_flag_tasks),
                        "message": f"{len(red_flag_tasks)} red flag(s) triggered",
                    }
                )

        except Exception as e:  # noqa: BLE001 -- any failure must hold, never release
            # FAIL CLOSED: a safety state that cannot be read is not a safe state. The
            # day is held with a structured reason; the web names it in the reader's
            # language, and a clinician sees the error. It used to be logged at DEBUG
            # and returned "no hold", releasing today's exercises unchecked.
            import logging

            logging.getLogger(__name__).error(
                "plan_slicer safety_check_unavailable patient_id=%s plan_id=%s error_type=%s",
                patient_id,
                getattr(plan, "id", None),
                type(e).__name__,
            )
            result = {
                "hold": True,
                "reason": (
                    "Today's safety check could not be completed. "
                    "Contact your care team before continuing exercises."
                ),
                "alerts": [
                    {
                        "type": "safety_check_unavailable",
                        "severity": "RED",
                        "message": "Safety check could not be completed",
                    }
                ],
            }

        return result

    def _get_active_plan_and_rules(self, patient_id: int):
        """Get active plan and its visibility rules."""
        plan = (
            self.db.query(RehabPlan)
            .filter(
                RehabPlan.patient_id == patient_id,
                RehabPlan.is_current_version == True,
                RehabPlan.status.in_(["active", "paused", "delivered"]),
            )
            .order_by(RehabPlan.created_at.desc())
            .first()
        )

        visibility = None
        if plan:
            visibility = (
                self.db.query(PlanVisibilityRule)
                .filter(PlanVisibilityRule.plan_id == plan.id)
                .first()
            )
            # Create default rules if none exist
            if not visibility:
                visibility = PlanVisibilityRule(
                    plan_id=plan.id,
                    patient_id=patient_id,
                    preview_days=7,
                    current_unlocked_phase=plan.current_phase_number or 1,
                )
                self.db.add(visibility)
                self.db.commit()
                self.db.refresh(visibility)

        return plan, visibility

    def _get_tasks_for_date(self, patient_id: int, plan_id: int, target_date: date) -> list:
        """Get tasks for a specific date, respecting schedule shifts."""
        return (
            self.db.query(DailyTask)
            .filter(
                DailyTask.patient_id == patient_id,
                DailyTask.plan_id == plan_id,
                DailyTask.scheduled_date == target_date,
            )
            .order_by(DailyTask.id)
            .all()
        )

    def _serialize_tasks(self, tasks):
        from app.services.delivered_media_authority import task_media_urls
        urls = task_media_urls(self.db, tasks)
        results = []
        for task in tasks:
            item = self._serialize_task(task)
            item["video_url"] = urls.get(task.id)
            if not item["video_url"]:
                item["thumbnail_url"] = None
            results.append(item)
        return results

    def _serialize_task(self, task: DailyTask) -> dict:
        """Full task info for today (patient is doing it NOW)."""
        return {
            "id": task.id,
            "plan_id": task.plan_id,
            "name": task.exercise_name,
            "description": task.exercise_description,
            "sets": task.prescribed_sets,
            "reps": task.prescribed_reps,
            "hold_seconds": task.prescribed_hold_seconds,
            "duration_minutes": task.prescribed_duration_minutes,
            "video_url": task.exercise_video_url,
            "thumbnail_url": task.exercise_thumbnail_url,
            "precautions": task.precautions,
            "stop_if_pain_exceeds": task.stop_if_pain_exceeds,
            "status": task.status,
            "completed_sets": task.completed_sets,
            "completed_reps": task.completed_reps,
            "completed_duration_minutes": task.completed_duration_minutes,
            "pain_before": task.pain_level_before,
            "pain_after": task.pain_level_after,
        }

    def _serialize_task_preview(self, task: DailyTask) -> dict:
        """Limited task info for preview (patient sees what's coming, not full detail)."""
        return {
            "id": task.id,
            "name": task.exercise_name,
            "duration_minutes": task.prescribed_duration_minutes,
            "precautions": task.precautions,
            # NO sets/reps/video in preview — only when day arrives
        }
