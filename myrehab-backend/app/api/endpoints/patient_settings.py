"""Settings screen ("Sozlamalar") — one read endpoint, one write endpoint.

WHY THIS EXISTS
---------------
The screen has nine controls across three sections and, before this, the mobile
service could serve none of them:

  * `GET/PUT /api/notifications/preferences` is mounted only in `app/main.py`.
    It is absent from `MOBILE_ROUTER_REGISTRATIONS`, so on `myrehab-mobile-api`
    it 404s — the same failure mode as the device-token path in `mobile_devices`.
  * Its payload is doctor-shaped anyway: tier1-4 toggles, `mute_news`,
    `mute_clinical_cases`, digest slot times, `daily_push_cap`,
    `bundle_per_patient`. A patient settings screen has no use for any of it,
    and mounting that router would also give the mobile service a SECOND
    notification-list route on top of the one `patient_notifications` already
    provides.
  * The language lives on `users.preferred_language`, on a different router
    again, and `GET /api/auth/me` does not return it — so the app could write a
    language but never read back which chip to highlight.

So this follows `about_safety.py`: one call fills the screen, one call saves it.

WHAT IS DELIBERATELY NOT WRITABLE HERE
---------------------------------------
Medication reminder times. They are derived from `PatientMedication.dose_times`
through `resolve_dose_times` — a doctor's prescribed schedule, reported here so
the screen can show the patient WHEN dose nudges arrive, but not editable from
the patient app. Letting a patient move their own dose clocks is overriding a
prescription, which is a different decision from muting a notification.

The accessibility section (larger text, dark screen, "simulate no internet") has
no endpoint on purpose. Those are device render settings and a QA affordance; a
server that believes dark mode is on while the OS disagrees is a bug generator,
and none of them changes anything the backend does.
"""

from __future__ import annotations

from datetime import time as _time
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, get_user_id_as_int, require_patient
from app.core.clinic_time import clinic_today
from app.core.language_utils import (
    STORABLE_LANGUAGE_CODES,
    STORABLE_LANGUAGE_PATTERN,
)
from app.db.database import get_db
from app.models.notification import NotificationPreference
from app.models.patient import Patient
from app.models.patient_medication import PatientMedication
from app.models.user import User
from app.services.medication_schedule import (
    medication_active_on,
    medication_schedule_requires_configuration,
    resolve_dose_times,
)
from app.services.push_tokens import prefs_for, push_token_status

router = APIRouter(prefix="/patient", tags=["Patient App"])

# Endonyms, so the chip reads in the language it selects rather than in whatever
# the current interface language happens to be. `uz-cyrl` is a real STORABLE
# code, not a client-side rendering flag: `notification_templates.render`
# transliterates every notification for it and `RehabPlan.output_language`
# treats it as a distinct content language. Ordered as the screen shows them.
_LANGUAGE_NAMES: Dict[str, str] = {
    "uz": "O'zbekcha",
    "uz-cyrl": "Ўзбекча",
    "ru": "Русский",
    "en": "English",
}

# Named codes first (screen order), then anything added to the registry since —
# labelled by its code rather than dropped. A language the rest of the stack can
# store but this screen never offers is invisible to the patient; refusing to
# boot over a missing endonym would be a worse trade.
_LANGUAGE_OPTIONS: tuple = tuple(
    (code, _LANGUAGE_NAMES.get(code, code))
    for code in list(_LANGUAGE_NAMES)
    + [c for c in STORABLE_LANGUAGE_CODES if c not in _LANGUAGE_NAMES]
    if code in STORABLE_LANGUAGE_CODES
)

# Offered when the patient enables the check-in reminder without naming a time.
# Also what GET reports for a NULL column, so the screen always has a clock to
# show next to an off toggle.
DEFAULT_CHECKIN_TIME = _time(7, 0)

# `exercise_reminder_time_1/2` — the table holds exactly two slots.
_MAX_EXERCISE_SLOTS = 2


# ─── Schemas ────────────────────────────────────────────────────────────


class LanguageOption(BaseModel):
    code: str
    native: str


class ToggleWithTime(BaseModel):
    enabled: bool
    time: Optional[str] = None


class ToggleWithTimes(BaseModel):
    enabled: bool
    times: List[str] = Field(default_factory=list)


class Reminders(BaseModel):
    morning_checkin: ToggleWithTime
    medication: ToggleWithTimes
    exercise: ToggleWithTimes


class QuietHours(BaseModel):
    start: Optional[str] = None
    end: Optional[str] = None


class PushStatus(BaseModel):
    enabled: bool
    device_registered: bool


class SettingsResponse(BaseModel):
    language: str
    languages: List[LanguageOption]
    reminders: Reminders
    quiet_hours: QuietHours
    push: PushStatus


class SettingsUpdate(BaseModel):
    """Every field optional — the screen PATCHes one control at a time.

    `model_dump(exclude_unset=True)` is what separates "not sent" from "sent as
    null", which matters for the quiet-hours fields: null CLEARS the window.
    """

    language: Optional[str] = Field(default=None, pattern=STORABLE_LANGUAGE_PATTERN)

    checkin_reminder_enabled: Optional[bool] = None
    checkin_reminder_time: Optional[str] = None

    medication_reminders: Optional[bool] = None

    exercise_reminders: Optional[bool] = None
    exercise_reminder_times: Optional[List[str]] = None

    quiet_hours_start: Optional[str] = None
    quiet_hours_end: Optional[str] = None

    push_enabled: Optional[bool] = None


# ─── Helpers ────────────────────────────────────────────────────────────


def _fmt(value: Optional[_time]) -> Optional[str]:
    return value.strftime("%H:%M") if value else None


def _parse_hhmm(raw: Optional[str], field: str) -> Optional[_time]:
    """ "HH:MM" -> time, or None for null/blank (which CLEARS the slot).

    Rejects rather than coerces: a time this code could not read must not be
    silently stored as "off", because the patient would see a toggle they just
    enabled come back disabled with no error.
    """
    if raw is None or not str(raw).strip():
        return None
    try:
        hh, mm = str(raw).strip().split(":")[:2]
        return _time(int(hh), int(mm))
    except (ValueError, IndexError):
        raise HTTPException(
            status_code=422, detail=f"Invalid time format for {field}; expected HH:MM"
        )


def _flag(prefs: Optional[NotificationPreference], name: str, default: bool) -> bool:
    """Read a boolean toggle from a row that may not exist, or not be set.

    GET must not create the preference row — a read that writes turns every
    screen open into an INSERT on a table with a UNIQUE user_id. So `prefs` is
    None for a patient who has never saved a setting, and a row constructed but
    not yet flushed reads None on every boolean (the column default lands at
    INSERT). Both mean "not chosen", which is the default, not False.
    """
    value = getattr(prefs, name, None) if prefs is not None else None
    return default if value is None else bool(value)


def _resolve_patient(db: Session, user_id: int, clinic_id: int) -> Patient:
    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail="Patient profile not found")
    return patient


def _medication_times(db: Session, patient_id: int) -> List[str]:
    """The clock times at which dose reminders can arrive, deduplicated.

    Resolved through the SAME `resolve_dose_times` the reminder job uses, so the
    screen cannot advertise a time the job would never fire at. Gated on
    `medication_active_on` (the course window) but NOT on `medication_runs_on`
    (which weekdays): this is "when your medicine reminders arrive", not
    "today's schedule", and hiding a weekly drug's time on the six days it does
    not run would make the list change under the patient for no stated reason.
    """
    today = clinic_today()
    slots: set[str] = set()
    for med in db.query(PatientMedication).filter(PatientMedication.patient_id == patient_id).all():
        if not medication_active_on(med, today):
            continue
        if medication_schedule_requires_configuration(med):
            continue
        slots.update(resolve_dose_times(med.dose_times, med.frequency))
    return sorted(slots)


def _serialize(db: Session, user: User, patient: Patient) -> SettingsResponse:
    prefs = (
        db.query(NotificationPreference).filter(NotificationPreference.user_id == user.id).first()
    )
    checkin_time = getattr(prefs, "checkin_reminder_time", None) if prefs else None
    exercise_times = [
        _fmt(slot)
        for slot in (
            getattr(prefs, "exercise_reminder_time_1", None) if prefs else None,
            getattr(prefs, "exercise_reminder_time_2", None) if prefs else None,
        )
        if slot
    ]
    linked, _platform = push_token_status(db, user.id)

    return SettingsResponse(
        # Stored NULL means "never chosen", and the app defaults to Uzbek — the
        # same fallback `notification_templates.resolve_user_lang` applies, so
        # the chip on screen matches the language notifications arrive in.
        language=(user.preferred_language or "uz"),
        languages=[LanguageOption(code=code, native=name) for code, name in _LANGUAGE_OPTIONS],
        reminders=Reminders(
            morning_checkin=ToggleWithTime(
                # The column IS the toggle: NULL = off. Reporting the default
                # clock alongside `enabled: false` gives the screen something to
                # render without claiming a time is stored.
                enabled=checkin_time is not None,
                time=_fmt(checkin_time or DEFAULT_CHECKIN_TIME),
            ),
            medication=ToggleWithTimes(
                enabled=_flag(prefs, "medication_reminders", True),
                times=_medication_times(db, patient.id),
            ),
            exercise=ToggleWithTimes(
                enabled=_flag(prefs, "task_reminders", True),
                times=exercise_times,
            ),
        ),
        quiet_hours=QuietHours(
            start=_fmt(getattr(prefs, "quiet_hours_start", None) if prefs else None),
            end=_fmt(getattr(prefs, "quiet_hours_end", None) if prefs else None),
        ),
        push=PushStatus(
            enabled=_flag(prefs, "push_enabled", True),
            device_registered=linked,
        ),
    )


# ─── Endpoints ──────────────────────────────────────────────────────────


@router.get("/settings", response_model=SettingsResponse)
def get_settings(
    current_user=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Everything the settings screen renders, in one call."""
    user_id = get_user_id_as_int(current_user)
    patient = _resolve_patient(db, user_id, clinic_id)
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return _serialize(db, user, patient)


@router.patch("/settings", response_model=SettingsResponse)
def update_settings(
    payload: SettingsUpdate,
    current_user=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Save one or more controls and return the whole screen as now stored.

    Returning the full state rather than `{"status": "updated"}` is deliberate:
    several controls are derived (the check-in clock the server chose, the
    medication times, whether a device is registered), so a client that
    optimistically renders its own guess will drift from what actually fires.
    """
    user_id = get_user_id_as_int(current_user)
    patient = _resolve_patient(db, user_id, clinic_id)
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    fields = payload.model_dump(exclude_unset=True)
    prefs = prefs_for(db, user_id)

    if "language" in fields:
        user.preferred_language = fields["language"]
        db.add(user)

    # Enabled and time are one column, so they are resolved together rather
    # than in field order — otherwise `{enabled: true, time: "08:00"}` would
    # depend on which key pydantic happened to emit first.
    if "checkin_reminder_enabled" in fields or "checkin_reminder_time" in fields:
        requested = _parse_hhmm(fields.get("checkin_reminder_time"), "checkin_reminder_time")
        enabled = fields.get("checkin_reminder_enabled", prefs.checkin_reminder_time is not None)
        if not enabled:
            prefs.checkin_reminder_time = None
        else:
            prefs.checkin_reminder_time = (
                requested or prefs.checkin_reminder_time or DEFAULT_CHECKIN_TIME
            )

    if "medication_reminders" in fields:
        prefs.medication_reminders = bool(fields["medication_reminders"])

    if "exercise_reminders" in fields:
        prefs.task_reminders = bool(fields["exercise_reminders"])

    if "exercise_reminder_times" in fields:
        raw = fields["exercise_reminder_times"] or []
        if len(raw) > _MAX_EXERCISE_SLOTS:
            raise HTTPException(
                status_code=422,
                detail=f"at most {_MAX_EXERCISE_SLOTS} exercise reminder times are supported",
            )
        parsed = [_parse_hhmm(v, "exercise_reminder_times") for v in raw]
        parsed += [None] * (_MAX_EXERCISE_SLOTS - len(parsed))
        prefs.exercise_reminder_time_1, prefs.exercise_reminder_time_2 = parsed

    for field in ("quiet_hours_start", "quiet_hours_end"):
        if field in fields:
            setattr(prefs, field, _parse_hhmm(fields[field], field))

    if "push_enabled" in fields:
        prefs.push_enabled = bool(fields["push_enabled"])

    db.add(prefs)
    db.commit()
    db.refresh(prefs)
    return _serialize(db, user, patient)
