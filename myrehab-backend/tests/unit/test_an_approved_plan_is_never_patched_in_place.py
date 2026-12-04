"""An approved or generated plan is never rewritten in place by the plan PATCH routes.

Edit audit D5 (2026-10-07): PATCH /api/plans/{id}/red-flags, /clinical-context,
/goals, /phase and /clinical-notes rewrote an approved or delivered generated
plan with no lock, no version and no re-approval, and delivery then signed the
patched content. A plan is written there only while it is a mutable manual
draft, under the row lock that serialises against approval; a generated or
approved plan changes only through the versioned review edit.
"""
import json
from types import SimpleNamespace as S

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.endpoints import plan_save as api
from app.models.ai_audit_log import AIAuditLog
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.plan_exercise import PlanExercise
from app.models.plan_generation_job import PlanGenerationJob
from app.models.rehab_plan import RehabPlan
from tests.fixture_schema import create_tables


class IsolatedSession(Session):
    def query(self, *entities, **kwargs):
        return super().query(*entities, **kwargs).enable_eagerloads(False)


@pytest.fixture
def db(tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "plan_save.db"))
    # DoctorPatient selectin-loads its assignment history (doctor_patient.py), as production maps it.
    for model in (RehabPlan, PlanExercise, DoctorPatient, DoctorPatientAssignmentEvent, PlanGenerationJob, AIAuditLog):
        create_tables(engine, model)
    with IsolatedSession(engine) as session:
        session.add(RehabPlan(id=20, clinic_id=3, patient_id=4, doctor_id=7, status="draft", is_approved=False,
                              diagnosis="Synthetic fixture", plan_text="Synthetic plan fixture",
                              red_flags=["Original flag"], short_term_goals=json.dumps(["Original goal"])))
        # The treating doctor: plan routes admit only the doctor who holds the
        # patient now (plan_exercises.verify_doctor_access -> doctor_holds_plan),
        # checked before the plan's state, as production does.
        session.add(DoctorPatient(doctor_id=7, patient_id=4, clinic_id=3, status="active"))
        session.commit()
        yield session
    engine.dispose()


def invoke(db, route):
    args = dict(current_user=S(id=7, role="doctor"), db=db, clinic_id=3)
    if route == "red-flags":
        return api.patch_plan_red_flags(20, api.PlanRedFlagsPatch(red_flags=["Changed flag"]), **args)
    if route == "clinical-context":
        return api.patch_plan_clinical_context(20, api.PlanClinicalContextPatch(medications=["Changed"]), **args)
    if route == "goals":
        return api.patch_plan_goals(20, api.PlanGoalsPatch(short_term_goals=["Changed goal"]), **args)
    if route == "phase":
        return api.patch_plan_phase(20, api.PlanPhasePatch(phase_number=1, expected_duration_days=99), **args)
    if route == "clinical-notes":
        return api.patch_plan_clinical_notes(20, api.PlanClinicalNotesPatch(clinical_notes="Changed notes"), **args)
    raise AssertionError(route)


ROUTES = ["red-flags", "clinical-context", "goals", "phase", "clinical-notes"]


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("kind", ["approved", "generated", "imported", "linked_job", "superseded"])
def test_an_approved_or_generated_plan_is_refused_and_unchanged(db, route, kind):
    plan = db.get(RehabPlan, 20)
    if kind == "approved":
        plan.status, plan.is_approved = "approved", True
    if kind == "superseded":
        plan.is_current_version = False
    if kind == "generated":
        plan.ai_provider = "fixture-provider"
    if kind == "imported":
        plan.ai_raw_response = {"phases": [{"phase_number": 1, "duration_days": 14}]}
    if kind == "linked_job":
        db.add(PlanGenerationJob(id="fixture-job", doctor_id=7, clinic_id=3, patient_id=4, plan_id=20,
                                 status="approved", request_hash="fixture", request_payload={}))
    db.commit()
    with pytest.raises(HTTPException) as error:
        invoke(db, route)
    assert error.value.status_code == 409
    db.expire_all()
    stored = db.get(RehabPlan, 20)
    assert stored.red_flags == ["Original flag"] and stored.plan_text == "Synthetic plan fixture"
    assert json.loads(stored.short_term_goals) == ["Original goal"]
    assert stored.ai_raw_response in (None, {"phases": [{"phase_number": 1, "duration_days": 14}]})


@pytest.mark.parametrize("route", ["red-flags", "goals", "clinical-notes"])
def test_a_manual_draft_stays_editable_through_its_own_columns(db, route):
    invoke(db, route)
    db.expire_all()
    stored = db.get(RehabPlan, 20)
    assert stored.ai_raw_response is None
    changed = {"red-flags": stored.red_flags == ["Changed flag"],
               "goals": json.loads(stored.short_term_goals) == ["Changed goal"],
               "clinical-notes": stored.plan_text == "Changed notes"}
    assert changed[route]


@pytest.mark.parametrize("route", ["clinical-context", "phase"])
def test_a_manual_draft_is_never_given_a_forged_generated_json(db, route):
    with pytest.raises(HTTPException) as error:
        invoke(db, route)
    assert error.value.status_code == 409
    db.expire_all()
    assert db.get(RehabPlan, 20).ai_raw_response is None
