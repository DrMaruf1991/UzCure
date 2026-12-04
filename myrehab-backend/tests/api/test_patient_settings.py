"""Contract tests for /api/patient/settings and the toggles behind it.

TestClient plus dependency overrides — no DB, no network, matching
tests/api/test_about_safety.py.

What these lock in:

* `uz-cyrl` is selectable. The rest of the stack has stored and rendered it for
  a while (STORABLE_LANGUAGE_CODES, notification_templates transliteration), but
  four separate hand-written copies of `^(en|ru|uz)$` meant no write path
  accepted it. A screen offering a chip the server 422s on is worse than one
  that never offered it.
* GET does not create the preference row. A read that writes turns opening the
  settings screen into an INSERT on a table with a UNIQUE user_id.
* Enabling the check-in reminder with no time picks the default rather than
  storing NULL — NULL is how this schema spells "off", so the toggle would have
  come back off immediately.
* Each toggle actually suppresses its own event types and nothing else. The
  medicine switch must not silence exercise nudges, and the patient's
  "doctor messages" switch must silence `doctor_message_to_patient` — the event
  the patient actually receives, which the tuple used to miss entirely.
"""

from datetime import time
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints import patient_settings
from app.db.database import get_db
from app.models.notification import NotificationPreference
from app.models.patient import Patient
from app.models.user import User
from app.services.notification_router import UnifiedNotificationRouter


# ── Fake session ───────────────────────────────────────────────────────


class _FakeQuery:
    def __init__(self, result: Any):
        self._result = result if isinstance(result, list) else ([] if result is None else [result])

    def filter(self, *a, **k):
        return self

    def all(self) -> List[Any]:
        return self._result

    def first(self):
        return self._result[0] if self._result else None


class _FakeDB:
    def __init__(self):
        self.added: list = []
        self.committed = False
        self.flushed = False
        self._results: Dict[Any, Any] = {}

    def set_result(self, key, result):
        self._results[key] = result

    def query(self, *entities):
        key = entities[0] if len(entities) == 1 else entities
        return _FakeQuery(self._results.get(key, []))

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        self.flushed = True

    def commit(self):
        self.committed = True

    def refresh(self, obj):
        pass


def _prefs(**overrides) -> NotificationPreference:
    prefs = NotificationPreference(user_id=10)
    defaults = dict(
        push_enabled=True,
        task_reminders=True,
        doctor_messages=True,
        medication_reminders=True,
        quiet_hours_start=None,
        quiet_hours_end=None,
        exercise_reminder_time_1=None,
        exercise_reminder_time_2=None,
        checkin_reminder_time=None,
        push_token=None,
        push_platform=None,
    )
    defaults.update(overrides)
    for field, value in defaults.items():
        setattr(prefs, field, value)
    return prefs


def _db_with(prefs=None, medications=None) -> _FakeDB:
    db = _FakeDB()
    db.set_result(Patient, [SimpleNamespace(id=7, user_id=10, clinic_id=1)])
    db.set_result(User, [SimpleNamespace(id=10, preferred_language=None)])
    db.set_result(NotificationPreference, [prefs] if prefs is not None else [])
    db.set_result(patient_settings.PatientMedication, medications or [])
    return db


def _client(db: _FakeDB, role: str = "patient") -> TestClient:
    app = FastAPI()
    app.include_router(patient_settings.router, prefix="/api")

    def _db_dep():
        yield db

    async def _user_dep():
        return SimpleNamespace(id=10, role=role)

    app.dependency_overrides[get_db] = _db_dep
    app.dependency_overrides[get_current_user] = _user_dep
    app.dependency_overrides[get_current_clinic_id] = lambda: 1
    return TestClient(app)


# ── Pure helpers ───────────────────────────────────────────────────────


class TestLanguageOptions:
    def test_every_storable_code_is_offered_in_screen_order(self):
        from app.core.language_utils import STORABLE_LANGUAGE_CODES

        codes = [code for code, _ in patient_settings._LANGUAGE_OPTIONS]
        assert codes == ["uz", "uz-cyrl", "ru", "en"]
        # A language the stack can store but this screen never offers is a chip
        # the patient can never reach.
        assert set(codes) == set(STORABLE_LANGUAGE_CODES)


class TestParseHhmm:
    def test_blank_clears_the_slot(self):
        assert patient_settings._parse_hhmm(None, "t") is None
        assert patient_settings._parse_hhmm("   ", "t") is None

    def test_valid_clocks_round_trip(self):
        assert patient_settings._parse_hhmm("07:00", "t") == time(7, 0)
        assert patient_settings._parse_hhmm("7:5", "t") == time(7, 5)
        assert patient_settings._fmt(time(7, 0)) == "07:00"
        assert patient_settings._fmt(None) is None

    @pytest.mark.parametrize("bad", ["noon", "07", "aa:bb", "25:00"])
    def test_unreadable_clocks_are_rejected_not_coerced(self, bad):
        # Coercing to None would store "off" for a toggle the patient just
        # switched on, with no error to explain it.
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            patient_settings._parse_hhmm(bad, "t")
        assert exc.value.status_code == 422


class TestFlagDefaults:
    def test_missing_row_and_unset_column_both_fall_back_to_the_default(self):
        assert patient_settings._flag(None, "push_enabled", True) is True
        # "Not chosen" is the default, not False.
        assert patient_settings._flag(SimpleNamespace(), "medication_reminders", True) is True
        assert (
            patient_settings._flag(SimpleNamespace(push_enabled=None), "push_enabled", True) is True
        )
        assert (
            patient_settings._flag(SimpleNamespace(task_reminders=False), "task_reminders", True)
            is False
        )


# ── GET /settings ──────────────────────────────────────────────────────


class TestGetSettings:
    def test_returns_the_whole_screen_in_one_call(self):
        db = _db_with(
            _prefs(
                exercise_reminder_time_1=time(9, 0),
                checkin_reminder_time=time(7, 30),
                quiet_hours_start=time(22, 0),
                quiet_hours_end=time(7, 0),
                push_token="fJpixxw5",
                push_platform="fcm",
            ),
            medications=[
                SimpleNamespace(
                    is_active=True,
                    start_date=None,
                    end_date=None,
                    dose_times=["21:00", "07:00"],
                    frequency="BID",
                ),
                SimpleNamespace(
                    is_active=True,
                    start_date=None,
                    end_date=None,
                    dose_times=["13:00"],
                    frequency="daily",
                ),
            ],
        )

        body = _client(db).get("/api/patient/settings").json()

        assert body["language"] == "uz"  # NULL column, same fallback as pushes
        assert body["reminders"]["morning_checkin"] == {"enabled": True, "time": "07:30"}
        # Doctor-owned clocks, deduplicated and sorted — never a stored pref.
        assert body["reminders"]["medication"]["times"] == ["07:00", "13:00", "21:00"]
        assert body["reminders"]["exercise"]["times"] == ["09:00"]
        assert body["quiet_hours"] == {"start": "22:00", "end": "07:00"}
        assert body["push"] == {"enabled": True, "device_registered": True}
        assert {o["code"] for o in body["languages"]} == {"uz", "uz-cyrl", "ru", "en"}

    def test_no_preference_row_reads_as_defaults_and_writes_nothing(self):
        # Opening the settings screen must not INSERT. user_id is UNIQUE, so a
        # read-that-writes races every other first-write on this table.
        db = _db_with(prefs=None)

        body = _client(db).get("/api/patient/settings").json()

        assert db.added == []
        assert db.committed is False
        assert body["reminders"]["medication"]["enabled"] is True
        assert body["reminders"]["exercise"]["enabled"] is True
        assert body["push"] == {"enabled": True, "device_registered": False}

    def test_disabled_checkin_still_reports_the_clock_it_would_use(self):
        # NULL is how this schema spells "off"; the screen still needs a time to
        # render next to the switch.
        db = _db_with(_prefs(checkin_reminder_time=None))
        body = _client(db).get("/api/patient/settings").json()
        assert body["reminders"]["morning_checkin"] == {"enabled": False, "time": "07:00"}

    def test_excluded_medications_contribute_no_times(self):
        # Same window predicate the reminder job applies, so the screen cannot
        # advertise a slot that will never fire.
        db = _db_with(
            _prefs(),
            medications=[
                SimpleNamespace(
                    is_active=False,
                    start_date=None,
                    end_date=None,
                    dose_times=["08:00"],
                    frequency="daily",
                )
            ],
        )
        body = _client(db).get("/api/patient/settings").json()
        assert body["reminders"]["medication"]["times"] == []

    def test_missing_patient_profile_is_404(self):
        db = _db_with(_prefs())
        db.set_result(Patient, [])
        assert _client(db).get("/api/patient/settings").status_code == 404

    def test_non_patient_is_rejected(self):
        db = _db_with(_prefs())
        assert _client(db, role="doctor").get("/api/patient/settings").status_code == 403


# ── PATCH /settings ────────────────────────────────────────────────────


class TestPatchSettings:
    def _patch(self, db, payload):
        return _client(db).patch("/api/patient/settings", json=payload)

    def test_cyrillic_uzbek_is_accepted(self):
        # The chip on screen. Four hand-written `^(en|ru|uz)$` copies used to
        # 422 it while the rest of the stack stored and transliterated it fine.
        db = _db_with(_prefs())
        user = db._results[User][0]

        response = self._patch(db, {"language": "uz-cyrl"})

        assert response.status_code == 200, response.text
        assert user.preferred_language == "uz-cyrl"
        assert response.json()["language"] == "uz-cyrl"

    def test_unknown_language_is_rejected(self):
        db = _db_with(_prefs())
        assert self._patch(db, {"language": "de"}).status_code == 422

    def test_enabling_checkin_without_a_time_uses_the_default(self):
        # Storing NULL here would mean the toggle came straight back off.
        db = _db_with(_prefs(checkin_reminder_time=None))
        prefs = db._results[NotificationPreference][0]

        body = self._patch(db, {"checkin_reminder_enabled": True}).json()

        assert prefs.checkin_reminder_time == patient_settings.DEFAULT_CHECKIN_TIME
        assert body["reminders"]["morning_checkin"] == {"enabled": True, "time": "07:00"}

    def test_enabling_checkin_with_a_time_stores_that_time(self):
        db = _db_with(_prefs(checkin_reminder_time=None))
        prefs = db._results[NotificationPreference][0]

        self._patch(db, {"checkin_reminder_enabled": True, "checkin_reminder_time": "08:15"})

        assert prefs.checkin_reminder_time == time(8, 15)

    def test_disabling_checkin_clears_the_column(self):
        db = _db_with(_prefs(checkin_reminder_time=time(7, 0)))
        prefs = db._results[NotificationPreference][0]

        self._patch(db, {"checkin_reminder_enabled": False})

        assert prefs.checkin_reminder_time is None

    def test_changing_the_time_alone_keeps_it_enabled(self):
        db = _db_with(_prefs(checkin_reminder_time=time(7, 0)))
        prefs = db._results[NotificationPreference][0]

        self._patch(db, {"checkin_reminder_time": "06:45"})

        assert prefs.checkin_reminder_time == time(6, 45)

    def test_exercise_times_fill_both_slots_and_clear_the_rest(self):
        db = _db_with(
            _prefs(exercise_reminder_time_1=time(9, 0), exercise_reminder_time_2=time(20, 0))
        )
        prefs = db._results[NotificationPreference][0]

        self._patch(db, {"exercise_reminder_times": ["10:30"]})

        assert prefs.exercise_reminder_time_1 == time(10, 30)
        assert prefs.exercise_reminder_time_2 is None

    def test_more_times_than_slots_is_rejected(self):
        db = _db_with(_prefs())
        response = self._patch(db, {"exercise_reminder_times": ["07:00", "12:00", "20:00"]})
        assert response.status_code == 422

    def test_toggles_map_to_their_own_columns(self):
        db = _db_with(_prefs())
        prefs = db._results[NotificationPreference][0]

        self._patch(
            db,
            {"medication_reminders": False, "exercise_reminders": False, "push_enabled": False},
        )

        assert prefs.medication_reminders is False
        assert prefs.task_reminders is False
        assert prefs.push_enabled is False
        assert db.committed is True

    def test_null_quiet_hours_clears_the_window(self):
        # exclude_unset is what separates "not sent" from "sent as null"; the
        # latter is the only way to switch quiet hours off.
        db = _db_with(_prefs(quiet_hours_start=time(22, 0), quiet_hours_end=time(7, 0)))
        prefs = db._results[NotificationPreference][0]

        self._patch(db, {"quiet_hours_start": None, "quiet_hours_end": None})

        assert prefs.quiet_hours_start is None
        assert prefs.quiet_hours_end is None

    def test_untouched_fields_are_left_alone(self):
        db = _db_with(_prefs(task_reminders=False, quiet_hours_start=time(22, 0)))
        prefs = db._results[NotificationPreference][0]

        self._patch(db, {"push_enabled": False})

        assert prefs.task_reminders is False
        assert prefs.quiet_hours_start == time(22, 0)

    def test_a_bad_clock_is_422_and_not_stored(self):
        db = _db_with(_prefs(checkin_reminder_time=time(7, 0)))
        prefs = db._results[NotificationPreference][0]

        assert self._patch(db, {"checkin_reminder_time": "half past seven"}).status_code == 422
        assert prefs.checkin_reminder_time == time(7, 0)
        assert db.committed is False


# ── The toggles have to actually mute ──────────────────────────────────


class TestPatientPushGate:
    """`_patient_push_allowed` is the ONLY gate on the patient push path, so an
    event type missing from its tuples is unmutable, not defaulted."""

    def _allowed(self, prefs, event_type):
        router = UnifiedNotificationRouter.__new__(UnifiedNotificationRouter)
        return router._patient_push_allowed(prefs, event_type, {"priority": "normal"})

    def test_medicine_switch_silences_dose_events_only(self):
        prefs = _prefs(medication_reminders=False)
        assert self._allowed(prefs, "medication_reminder") is False
        assert self._allowed(prefs, "medication_missed") is False
        # Two rows on the screen, two decisions: muting medicine must not mute
        # exercises.
        assert self._allowed(prefs, "task_reminder") is True

    def test_exercise_switch_silences_task_events_only(self):
        prefs = _prefs(task_reminders=False)
        assert self._allowed(prefs, "task_reminder") is False
        assert self._allowed(prefs, "adherence_nudge") is False
        assert self._allowed(prefs, "medication_reminder") is True

    def test_doctor_messages_switch_silences_the_event_patients_receive(self):
        # The tuple listed `doctor_message`, the DOCTOR-side tier-2 rule. The
        # event a patient actually gets is `doctor_message_to_patient`, so this
        # toggle silenced nothing it claimed to.
        prefs = _prefs(doctor_messages=False)
        assert self._allowed(prefs, "doctor_message_to_patient") is False
        assert self._allowed(prefs, "plan_update") is False

    def test_everything_passes_when_nothing_is_muted(self):
        prefs = _prefs()
        for event_type in (
            "task_reminder",
            "adherence_nudge",
            "medication_reminder",
            "medication_missed",
            "doctor_message_to_patient",
            "plan_update",
            "checkin_reminder",
        ):
            assert self._allowed(prefs, event_type) is True, event_type

    def test_an_unset_preference_does_not_silence_dose_reminders(self):
        # A row constructed but not yet flushed reads None on every boolean --
        # the column default lands at INSERT. Only an explicit False mutes, so
        # a half-built row cannot cost a patient a medication nudge.
        prefs = _prefs()
        del prefs.medication_reminders  # SQLAlchemy resets this to None
        assert prefs.medication_reminders is None
        assert self._allowed(prefs, "medication_reminder") is True


class TestCheckinReminderRule:
    def test_the_routing_rule_exists_and_never_bypasses_quiet_hours(self):
        from app.services.notification_router import ROUTING_RULES

        rule = ROUTING_RULES["checkin_reminder"]
        assert rule["target"] == "patient"
        # A missed self-report is not a clinical escalation; only `critical`
        # breaks through the quiet-hours window.
        assert rule["priority"] == "normal"
        assert rule["dedup_minutes"] == 720

    def test_the_push_navigates_to_the_checkin_screen(self):
        # Without a route the app opens whatever screen it was last on, which
        # defeats the entire nudge.
        from app.services.notification_service import _MOBILE_ROUTES

        assert _MOBILE_ROUTES["checkin_reminder"] == "/"

    def test_the_template_renders_in_every_supported_language(self):
        from app.services.notification_templates import render

        for lang in ("uz", "ru", "en", "uz-cyrl"):
            title, body = render("checkin_reminder", lang, None)
            assert title and body, lang
            # No {count} in this template — the job only fires when nothing is
            # logged, so there is never a number to interpolate.
            assert "{" not in title + body, lang
