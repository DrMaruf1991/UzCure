"""Patient 360 §6: the rehabilitation tab shows the authoritative plan as persisted, never a draft.

Goals → phases → exercises with dose, safety limits, the registry's reviewed instruction in the
reader's language (never translated again) and the media state. Before 2026-10-18 Patient 360
listed plan ids only; the doctor could not see the active exercises or play a video there.
"""
from __future__ import annotations

from uuid import uuid4

import pytest

from app.db.database import Base, SessionLocal, engine
from app.models.clinic import Clinic
from app.models.exercise_library import ExerciseLibrary
from app.models.patient import Patient
from app.models.plan_exercise import PlanExercise
from app.models.rehab_phase import RehabPhase
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from tests.conftest_sqlite_helper import create_all_sqlite_safe


@pytest.fixture(autouse=True)
def _schema():
    create_all_sqlite_safe(engine, Base)


@pytest.fixture
def world():
    db = SessionLocal()
    tag = uuid4().hex[:8]
    clinic = Clinic(name="C", slug=f"c-{tag}", city="Tashkent", is_active=True)
    db.add(clinic); db.commit()
    doctor = User(role="doctor", is_active=True, full_name="Dr D")
    puser = User(role="patient", is_active=True, full_name="P")
    db.add_all([doctor, puser]); db.commit()
    patient = Patient(clinic_id=clinic.id, user_id=puser.id, enrollment_status="active")
    db.add(patient); db.commit()
    ex_id = f"P360_TEST_{tag}"
    db.add(ExerciseLibrary(exercise_id=ex_id, canonical_name="Sit to stand", specialty="neuro",
                           display_name={"en": "Sit to stand", "ru": "Вставание со стула", "uz": "Stuldan turish", "uz-Latn": "Stuldan turish", "uz-Cyrl": "Стулдан туриш"},
                           instructions={"en": "Stand up slowly.", "ru": "Медленно встаньте.", "uz-Latn": "Sekin turing.", "uz-Cyrl": "Секин туринг."}))
    db.commit()
    try:
        yield db, clinic, doctor, patient, ex_id
    finally:
        db.rollback(); db.close()


def _plan(db, clinic, doctor, patient, *, status, approved, current=True):
    plan = RehabPlan(clinic_id=clinic.id, patient_id=patient.id, doctor_id=doctor.id, diagnosis="Left MCA stroke",
                     status=status, is_approved=approved, is_current_version=current, version_number=1.0,
                     total_phases=2, current_phase_number=1, short_term_goals="Transfers independently")
    db.add(plan); db.commit()
    return plan


def test_only_the_approved_executable_plan_is_shown(world):
    from app.features.patient360.application.current_plan_view import build_plan_view

    db, clinic, doctor, patient, _ex = world
    draft = _plan(db, clinic, doctor, patient, status="draft", approved=False)
    assert build_plan_view(db, patient.id, clinic.id)["plan"] is None   # a draft is never the plan
    # one current plan per patient and clinic (uq_rehab_plans_one_current_per_patient_clinic on PostgreSQL)
    draft.is_current_version = False
    db.commit()
    plan = _plan(db, clinic, doctor, patient, status="active", approved=True)
    view = build_plan_view(db, patient.id, clinic.id)
    assert view["plan"]["plan_id"] == plan.id and view["plan"]["short_term_goals"] == "Transfers independently"


def test_exercises_carry_the_reviewed_registry_text_in_the_readers_language_and_their_media_state(world):
    from app.features.patient360.application.current_plan_view import build_plan_view

    db, clinic, doctor, patient, ex_id = world
    plan = _plan(db, clinic, doctor, patient, status="delivered", approved=True)
    db.add(RehabPhase(plan_id=plan.id, clinic_id=clinic.id, phase_number=1, phase_name="Early", is_current=True))
    db.add_all([
        PlanExercise(plan_id=plan.id, clinic_id=clinic.id, phase_number=1, exercise_id=ex_id, exercise_name="sit-to-stand (author)",
                     exercise_description="Author text", sets=3, reps=10, stop_if_pain_exceeds=6, precautions="Use armrests",
                     video_url="/api/plans/jobs/j1/media/a1/content", video_source="doctor_added", sort_order=0),
        # a phase with no phase row: the exercise is still shown, never dropped
        PlanExercise(plan_id=plan.id, clinic_id=clinic.id, phase_number=2, exercise_id="CUSTOM_1", exercise_name="Breathing",
                     exercise_description="Slow breathing", sets=None, reps=None, duration_minutes=5, sort_order=0),
    ])
    db.commit()
    for lang, name, text in (("ru", "Вставание со стула", "Медленно встаньте."), ("uz", "Stuldan turish", "Sekin turing."),
                             ("uz-Cyrl", "Стулдан туриш", "Секин туринг."), ("en", "Sit to stand", "Stand up slowly.")):
        view = build_plan_view(db, patient.id, clinic.id, lang=lang)["plan"]
        first = view["phases"][0]["exercises"][0]
        assert (first["name"], first["instruction"], first["instruction_source"]) == (name, text, "registry"), lang
        assert (first["sets"], first["reps"], first["stop_if_pain_exceeds"], first["precautions"]) == (3, 10, 6, "Use armrests")
        assert first["media_state"] == "doctor_added"
    second = build_plan_view(db, patient.id, clinic.id, lang="ru")["plan"]["phases"][1]
    assert second["phase_number"] == 2 and second["name"] is None
    custom = second["exercises"][0]
    assert (custom["instruction"], custom["instruction_source"], custom["media_state"]) == ("Slow breathing", "plan", "missing")
