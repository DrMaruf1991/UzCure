"""
Today Tasks Endpoint - Patient-Facing Daily Task Generator
===========================================================
Returns ONLY today's rehabilitation tasks in simple language.
No diagnoses, no timelines, no clinical terminology.
English, Russian, Uzbek Latin and Uzbek Cyrillic — based on
patient.primary_language.
"""

from fastapi import APIRouter, HTTPException, Depends, status
from pydantic import BaseModel, Field
from typing import List, Literal, Optional
from app.core.clinic_time import clinic_today
from datetime import datetime, timezone

from app.db.database import get_db
from app.api.deps import get_current_user, get_current_clinic_id
from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from app.models.patient import Patient
from app.models.daily_task import DailyTask
from app.models.daily_log import DailyLog
from sqlalchemy.orm import Session
from app.core.messages import get_message, MessageKey
from app.core.language_utils import normalize_language
from app.domain.plan.lifecycle import PATIENT_VISIBLE_STATUSES
from app.api.deps.patient_access import assert_patient_access

# The patient side (the patient and their caregivers) sees a plan only once the
# doctor delivered it; clinicians see their own patients' plans in any state.
_PATIENT_SIDE_ROLES = frozenset({"patient", "caregiver"})


def _plan_for_caller(db: Session, current_user, plan_id: int, clinic_id: int, *, require_current: bool = True):
    """The plan a NON-patient caller may use on these routes, or None.

    The canonical guard (assert_patient_access) decides whether the caller may
    act for the plan's patient: an assigned doctor, a linked caregiver, a nurse
    with a visit or territory, a clinic admin of the clinic. Everyone else is
    refused 403 -- this route used to admit any plan id in the clinic.
    """
    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if plan is None:
        return None
    assert_patient_access(db, current_user, plan.patient_id, clinic_id)
    if current_user.role in _PATIENT_SIDE_ROLES and (
        str(plan.status or "").lower() not in {s.value for s in PATIENT_VISIBLE_STATUSES}
        or (require_current and not plan.is_current_version)
    ):
        # The patient side READS the plan the patient performs now, never one a
        # delivered revision replaced (R2). Feedback passes require_current=False:
        # it writes the patient's own daily log and reads no plan content, so a
        # stale id in the app must never drop a red-flag report.
        return None
    return plan


def _current_patient_plan(db: Session, patient_id: int, plan_id: int, clinic_id: int):
    """The patient's CURRENT plan with this id, if patient-visible, or None (R2).

    The one selector of all three Today routes (app.services.current_plan): by id
    alone, a plan a delivered revision had replaced still answered "today" and
    still reported its readiness and task totals (get_today_status kept the
    by-id selector after get_today_tasks was fixed). Feedback deliberately does
    not use it: see submit_today_feedback.
    """
    from app.services.current_plan import current_plans

    return (
        current_plans(
            db,
            patient_id=patient_id,
            clinic_id=clinic_id,
            statuses=PATIENT_VISIBLE_STATUSES,
            require_approval=False,
        )
        .filter(RehabPlan.id == plan_id)
        .first()
    )

# WIRE-3: Placeholder video URL filter (from video_filter.py)
_PLACEHOLDER_MARKERS = ("placeholder", "videos.myrehab.app", "example.com/video")


def _filter_video_url(url):
    """Suppress placeholder video URLs from patient-facing output."""
    if not url:
        return None
    if any(m in url.lower() for m in _PLACEHOLDER_MARKERS):
        return None
    return url


from app.schemas.responses import TodayTaskStatusResponse, TodayFeedbackResponse

router = APIRouter()


# ============================================================================
# TRILINGUAL DICTIONARIES
# ============================================================================

_GREETINGS = {
    "en": {
        "morning": "Good morning! Here's your exercise plan for today.",
        "afternoon": "Good afternoon! Here's your exercise plan for today.",
        "evening": "Good evening! Here's your exercise plan for today.",
    },
    "ru": {
        "morning": "Доброе утро! Вот ваш план упражнений на сегодня.",
        "afternoon": "Добрый день! Вот ваш план упражнений на сегодня.",
        "evening": "Добрый вечер! Вот ваш план упражнений на сегодня.",
    },
    "uz": {
        "morning": "Xayrli tong! Bugungi mashq rejangiz tayyor.",
        "afternoon": "Xayrli kun! Bugungi mashq rejangiz tayyor.",
        "evening": "Xayrli kech! Bugungi mashq rejangiz tayyor.",
    },
    "uz-cyrl": {
        "morning": "Хайрли тонг! Бугунги машқ режангиз тайёр.",
        "afternoon": "Хайрли кун! Бугунги машқ режангиз тайёр.",
        "evening": "Хайрли кеч! Бугунги машқ режангиз тайёр.",
    },
}


_EMPTY_PLAN = {
    "en": {
        "reminders": [
            "Your exercise plan is being prepared",
            "Please check back soon or contact your doctor",
        ],
    },
    "ru": {
        "reminders": [
            "Ваш план упражнений подготавливается",
            "Пожалуйста, зайдите позже или свяжитесь с врачом",
        ],
    },
    "uz": {
        "reminders": [
            "Mashq rejangiz tayyorlanmoqda",
            "Iltimos, keyinroq tekshiring yoki shifokoringizga murojaat qiling",
        ],
    },
    "uz-cyrl": {
        "reminders": [
            "Машқ режангиз тайёрланмоқда",
            "Илтимос, кейинроқ текширинг ёки шифокорингизга мурожаат қилинг",
        ],
    },
}



_DURATION_LABELS = {
    "en": {
        "sets_of": "{s} sets of {r}",
        "times": "{r} times",
        "hold": "hold {h} seconds each",
        "minutes": "{m} minutes",
        "default": "As instructed",
    },
    "ru": {
        "sets_of": "{s} подходов по {r}",
        "times": "{r} раз",
        "hold": "удерживайте {h} секунд",
        "minutes": "{m} минут",
        "default": "По инструкции",
    },
    "uz": {
        "sets_of": "{s} set, har biri {r} ta",
        "times": "{r} marta",
        "hold": "har birini {h} soniya ushlang",
        "minutes": "{m} daqiqa",
        "default": "Ko'rsatma bo'yicha",
    },
    "uz-cyrl": {
        "sets_of": "{s} тўплам, ҳар бири {r} марта",
        "times": "{r} марта",
        "hold": "ҳар бирини {h} сония ушлаб туринг",
        "minutes": "{m} дақиқа",
        "default": "Кўрсатма бўйича",
    },
}

_PERFORM_TEMPLATE = {
    "en": "Perform {name} as demonstrated in the video.",
    "ru": "Выполните {name} как показано в видео.",
    "uz": "{name} mashqini videodagi kabi bajaring.",
    "uz-cyrl": "{name} машқини видеодагидек бажаринг.",
}

_PAIN_ABOVE = {
    "en": "Pain goes above {v}/10",
    "ru": "Боль выше {v}/10",
    "uz": "Og'riq {v}/10 dan oshsa",
    "uz-cyrl": "Оғриқ {v}/10 дан ошса",
}

_REMEMBER = {
    "en": "Remember: {v}",
    "ru": "Помните: {v}",
    "uz": "Eslatma: {v}",
    "uz-cyrl": "Эслатма: {v}",
}

# This endpoint dispatches no care-team notice (it records the day's log only),
# so its message never claims one ("will be notified" was sent to patients while
# nothing was sent). A claim about a notice comes from care_team_notice only.
_FEEDBACK_MSG = {
    "en": {
        "ok": "Thank you for your feedback!",
        "concern": "We've noted some concerns.",
    },
    "ru": {
        "ok": "Спасибо за ваш отзыв!",
        "concern": "Мы отметили некоторые проблемы.",
    },
    "uz": {
        "ok": "Fikr-mulohazangiz uchun rahmat!",
        "concern": "Ba'zi muammolar qayd etildi.",
    },
    "uz-cyrl": {
        "ok": "Фикр-мулоҳазангиз учун раҳмат!",
        "concern": "Айрим муаммолар қайд этилди.",
    },
}


# ============================================================================
# PYDANTIC MODELS
# ============================================================================


class PatientFeedback(BaseModel):
    """Patient's daily feedback"""

    pain_score: Optional[int] = Field(None, ge=0, le=10)  # NRS 0-10 (Hawker et al. 2011)
    fatigue_level: Optional[Literal["mild", "moderate", "severe"]] = None
    completed_tasks: Optional[List[str]] = None
    skipped_tasks: Optional[List[str]] = None
    dizziness: bool = False
    chest_discomfort: bool = False
    shortness_of_breath: bool = False
    fell_or_nearly_fell: bool = False
    comments: Optional[str] = None


def _reported_event_codes(feedback: PatientFeedback) -> List[str]:
    """Every explicit patient report, each as itself (S9, P6).

    Shortness of breath and dizziness were forwarded only TOGETHER, as an inferred
    "CARDIOPULMONARY_SYMPTOMS"; either one alone reached no clinician. No combination
    rule decides which report matters: each is passed on as the patient made it."""
    events = []
    if feedback.chest_discomfort:
        events.append("CHEST_DISCOMFORT")
    if feedback.fell_or_nearly_fell:
        events.append("FALL_EVENT")
    if feedback.shortness_of_breath:
        events.append("SHORTNESS_OF_BREATH")
    if feedback.dizziness:
        events.append("DIZZINESS")
    return events


class TodayTask(BaseModel):
    """Single task for patient"""

    task_id: str
    name: str
    simple_instruction: str
    duration_or_reps: str
    intensity: str
    rest_guidance: str
    stop_if: List[str]
    video_url: Optional[str] = None
    entry_type: str = "exercise"  # "exercise" or "education"


class TodayPlanResponse(BaseModel):
    """Patient-facing today's plan"""

    date: str
    greeting: str
    total_tasks: int
    estimated_time_minutes: int
    tasks: List[TodayTask]
    general_reminders: List[str]
    emergency_contacts: dict


# ============================================================================
# HELPER FUNCTIONS (language-aware)
# ============================================================================


def generate_stop_rules_simple(
    exercise_precautions: Optional[str] = None, lang: str = "en"
) -> List[str]:
    """Expose only clinician-approved exercise precautions."""
    return [exercise_precautions] if exercise_precautions else []


def format_duration_or_reps(exercise, lang: str = "en") -> str:
    """Format the duration/reps in patient-friendly way."""
    labels = _DURATION_LABELS.get(lang, _DURATION_LABELS["en"])
    parts = []

    if exercise.sets and exercise.reps:
        parts.append(labels["sets_of"].format(s=exercise.sets, r=exercise.reps))
    elif exercise.reps:
        parts.append(labels["times"].format(r=exercise.reps))

    if exercise.hold_seconds:
        parts.append(labels["hold"].format(h=exercise.hold_seconds))

    if exercise.duration_minutes:
        parts.append(labels["minutes"].format(m=exercise.duration_minutes))

    return ", ".join(parts)


def get_greeting(lang: str = "en") -> str:
    """Get time-appropriate greeting."""
    greetings = _GREETINGS.get(lang, _GREETINGS["en"])
    hour = datetime.now(timezone.utc).hour
    if hour < 12:
        return greetings["morning"]
    elif hour < 17:
        return greetings["afternoon"]
    else:
        return greetings["evening"]


def _get_patient_language(db: Session, current_user, clinic_id: int) -> str:
    """Get patient UI language while preserving the Uzbek script variant."""
    if current_user.role == "patient":
        patient = (
            db.query(Patient)
            .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
            .first()
        )
        if patient and patient.primary_language:
            if patient.primary_language.lower().replace("_", "-") == "uz-cyrl":
                return "uz-cyrl"
            return normalize_language(patient.primary_language)
    return "en"


# ============================================================================
# ENDPOINTS
# ============================================================================


@router.get(
    "/today",
    response_model=TodayPlanResponse,
    summary="Get today's rehabilitation tasks",
    description="Returns today's exercise tasks in patient-friendly language. "
    "English, Russian, Uzbek Latin and Uzbek Cyrillic support. Exercises carry the names the approved plan gives them, "
    "video URLs are filtered for placeholders, and safety stop-rules are included.",
    responses={
        404: {"description": "Active plan not found or patient profile missing"},
    },
)
def get_today_tasks(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    lang = _get_patient_language(db, current_user, clinic_id)

    # Verify patient has access to this plan
    if current_user.role == "patient":
        patient = (
            db.query(Patient)
            .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
            .first()
        )
        if not patient:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=get_message(MessageKey.PROFILE_NOT_FOUND),
            )

        # R2: the patient's CURRENT plan only.
        plan = _current_patient_plan(db, patient.id, plan_id, clinic_id)
    else:
        plan = _plan_for_caller(db, current_user, plan_id, clinic_id)

    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.ACTIVE_PLAN_NOT_FOUND),
        )

    # Get active exercises for this plan - filtered for TODAY
    today = clinic_today()
    day_of_week = today.strftime("%A").lower()

    all_exercises = (
        db.query(PlanExercise)
        .filter(PlanExercise.plan_id == plan_id, PlanExercise.is_active == True)
        .order_by(PlanExercise.sort_order)
        .all()
    )

    exercises = []
    for ex in all_exercises:
        scheduled_days = getattr(ex, "scheduled_days", None)
        frequency = getattr(ex, "frequency", "daily")
        if frequency == "daily" or not scheduled_days:
            exercises.append(ex)
        elif scheduled_days and day_of_week in scheduled_days.lower():
            exercises.append(ex)

    empty = _EMPTY_PLAN.get(lang, _EMPTY_PLAN["en"])
    if not exercises:
        return TodayPlanResponse(
            date=clinic_today().isoformat(),
            greeting=get_greeting(lang),
            total_tasks=0,
            estimated_time_minutes=0,
            tasks=[],
            general_reminders=empty["reminders"],
            emergency_contacts={"doctor": "", "emergency": ""},
        )

    # Convert exercises to patient-friendly tasks
    tasks = []
    total_minutes = 0
    pain_tpl = _PAIN_ABOVE.get(lang, _PAIN_ABOVE["en"])

    from app.services.delivered_media_authority import plan_media_urls
    media_urls = plan_media_urls(db, exercises)
    for idx, exercise in enumerate(exercises):
        exercise_minutes = exercise.duration_minutes or 0
        total_minutes += exercise_minutes

        simple_instruction = exercise.exercise_description or ""

        stop_rules = generate_stop_rules_simple(exercise.precautions, lang)
        if exercise.stop_if_pain_exceeds:
            stop_rules.insert(0, pain_tpl.format(v=exercise.stop_if_pain_exceeds))

        # S9: the patient sees the exercise under the name the approved plan gives it.
        # simplify_exercise_name rewrote it by substring keyword ("rom" -> "Movement
        # exercise" also matched "pROMenade"; "isometric" -> "Hold and squeeze"), so the
        # patient's task named a different exercise than the plan, the video and the
        # instructions. Every delivered row is a registry exercise (the second Python
        # registry that carried an "education" entry type is not consulted).
        task = TodayTask(
            task_id=f"task_{exercise.id}",
            name=exercise.exercise_name,
            simple_instruction=simple_instruction,
            duration_or_reps=format_duration_or_reps(exercise, lang),
            intensity="",
            rest_guidance="",
            stop_if=stop_rules,
            # WIRE-3: Filter placeholder video URLs before sending to patient
            video_url=_filter_video_url(media_urls.get(exercise.id)),
            entry_type="exercise",
        )
        tasks.append(task)

    reminders = []
    if plan.weight_bearing_status:
        remember_tpl = _REMEMBER.get(lang, _REMEMBER["en"])
        reminders.insert(0, remember_tpl.format(v=plan.weight_bearing_status))

    return TodayPlanResponse(
        date=clinic_today().isoformat(),
        greeting=get_greeting(lang),
        total_tasks=len(tasks),
        estimated_time_minutes=total_minutes,
        tasks=tasks,
        general_reminders=reminders,
        emergency_contacts={"doctor": "", "emergency": ""},
    )


@router.post(
    "/today/feedback",
    response_model=TodayFeedbackResponse,
    summary="Submit daily exercise feedback",
    description="Patient submits end-of-day feedback including pain score, fatigue level, "
    "completed/skipped tasks, and reported events. Every explicitly reported event (chest "
    "discomfort, fall, shortness of breath, dizziness) and a pain score above, or not judgeable "
    "against, the patient's plan stop threshold goes to doctor review.",
    responses={
        404: {"description": "Plan or patient not found"},
    },
)
def submit_today_feedback(
    plan_id: int,
    feedback: PatientFeedback,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    lang = _get_patient_language(db, current_user, clinic_id)

    if current_user.role == "patient":
        patient = (
            db.query(Patient)
            .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
            .first()
        )
        if not patient:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=get_message(MessageKey.PROFILE_NOT_FOUND),
            )

        # NOT the current-plan selector: feedback writes the patient's own daily
        # log (patient and date) and reads no plan content. A red-flag report sent
        # with the id of a replaced plan must still reach the record.
        plan = (
            db.query(RehabPlan)
            .filter(
                RehabPlan.id == plan_id,
                RehabPlan.patient_id == patient.id,
                RehabPlan.clinic_id == clinic_id,
                RehabPlan.status.in_([s.value for s in PATIENT_VISIBLE_STATUSES]),
            )
            .first()
        )
        if not plan:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.PLAN_NOT_FOUND)
            )
    else:
        plan = _plan_for_caller(db, current_user, plan_id, clinic_id, require_current=False)
        if not plan:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.PLAN_NOT_FOUND)
            )
        patient = (
            db.query(Patient)
            .filter(Patient.id == plan.patient_id, Patient.clinic_id == clinic_id)
            .first()
        )

    red_flags = _reported_event_codes(feedback)
    # A reported pain score is judged as the daily check-in judges it: against this
    # patient's plan stop threshold; no recorded threshold means it cannot be judged
    # and goes to the clinician (fail closed). It is never compared with a fixed number.
    pain_review_code = None
    if feedback.pain_score is not None and patient is not None:
        from app.services.safety_monitor import SafetyMonitor

        judgement = SafetyMonitor(db).check_exercise_safety(
            patient_id=patient.id,
            pain_level=feedback.pain_score,
            fatigue_level=feedback.fatigue_level,
            exercise_type="daily_feedback",
        )
        if judgement.get("escalate"):
            pain_review_code = judgement.get("code")

    needs_doctor_review = bool(red_flags) or pain_review_code is not None
    # Feedback is evidence for clinician review, not authority to mutate or
    # recommend progression/regression. That requires the approved patient plan.
    adjustment = "clinician_review" if needs_doctor_review else "maintain"

    # Persist daily log so today/status reflects feedback_submitted=True.
    if patient is not None:
        today = clinic_today()
        from app.services.daily_log_repo import get_or_create_daily_log

        log = get_or_create_daily_log(db, patient.id, today)
        if feedback.pain_score is not None:
            log.pain_score = feedback.pain_score
        if feedback.fatigue_level is not None:
            log.fatigue_level = feedback.fatigue_level
        if feedback.comments:
            log.notes = feedback.comments
        if feedback.fell_or_nearly_fell:
            log.alert_triggered = True
            log.alert_type = "FALL_EVENT"
        elif feedback.chest_discomfort:
            log.alert_triggered = True
            log.alert_type = "CHEST_DISCOMFORT"
        log.something_wrong = needs_doctor_review
        db.commit()

    fb_msgs = _FEEDBACK_MSG.get(lang, _FEEDBACK_MSG["en"])
    return {
        "status": "received",
        "date": clinic_today().isoformat(),
        "red_flags_detected": red_flags,
        "needs_doctor_review": needs_doctor_review,
        "plan_adjustment": adjustment,
        "message": fb_msgs["ok"] if not needs_doctor_review else fb_msgs["concern"],
    }


@router.get(
    "/today/status",
    response_model=TodayTaskStatusResponse,
    summary="Check today's exercise status",
    description="Returns whether today's plan is ready (approved/active), feedback has been submitted, "
    "and task completion counts.",
)
def get_today_status(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):

    patient = None
    if current_user.role == "patient":
        patient = (
            db.query(Patient)
            .filter(Patient.user_id == current_user.id, Patient.clinic_id == clinic_id)
            .first()
        )
        if not patient:
            raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))

        plan = _current_patient_plan(db, patient.id, plan_id, clinic_id)
    else:
        plan = _plan_for_caller(db, current_user, plan_id, clinic_id)

    if not plan:
        return {
            "status": "ok",
            "tasks": {
                "date": clinic_today().isoformat(),
                "plan_ready": False,
                "feedback_submitted": False,
                "tasks_completed": 0,
                "tasks_total": 0,
                "message": "No active plan found",
            },
            "date": clinic_today().isoformat(),
            "plan_ready": False,
            "feedback_submitted": False,
            "tasks_completed": 0,
            "tasks_total": 0,
            "message": "No active plan found",
        }

    today = clinic_today()
    target_patient_id = (
        patient.id if current_user.role == "patient" and patient else plan.patient_id
    )

    exercise_count = (
        db.query(PlanExercise)
        .filter(PlanExercise.plan_id == plan_id, PlanExercise.is_active == True)
        .count()
    )

    today_task_total = (
        db.query(DailyTask)
        .filter(
            DailyTask.patient_id == target_patient_id,
            DailyTask.plan_id == plan_id,
            DailyTask.scheduled_date == today,
        )
        .count()
    )
    today_task_done = (
        db.query(DailyTask)
        .filter(
            DailyTask.patient_id == target_patient_id,
            DailyTask.plan_id == plan_id,
            DailyTask.scheduled_date == today,
            DailyTask.completed_at.isnot(None),
        )
        .count()
    )

    feedback_submitted = (
        db.query(DailyLog)
        .filter(
            DailyLog.patient_id == target_patient_id,
            DailyLog.log_date == today,
            DailyLog.pain_score.isnot(None),
        )
        .first()
        is not None
    )

    # Design-1 deliver gate: `approved` is NOT patient-visible — only a
    # delivered plan is "ready" for the patient (mirrors get_today_tasks).
    plan_ready = str(getattr(plan, "status", "")).lower() in {
        s.value for s in PATIENT_VISIBLE_STATUSES
    }

    return {
        "status": "ok",
        "tasks": {
            "date": today.isoformat(),
            "plan_ready": plan_ready,
            "feedback_submitted": feedback_submitted,
            "tasks_completed": int(today_task_done),
            "tasks_total": int(today_task_total or exercise_count or 0),
        },
        "date": today.isoformat(),
        "plan_ready": plan_ready,
        "feedback_submitted": feedback_submitted,
        "tasks_completed": int(today_task_done),
        "tasks_total": int(today_task_total or exercise_count or 0),
    }
