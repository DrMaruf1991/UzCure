"""The doctor who may approve, edit or steer a plan is the doctor who treats its patient NOW.

Authorship is history, not authority: `rehab_plans.doctor_id` records who wrote a plan and
cannot say whether that doctor still treats the patient after a transfer or discharge. The
engine settled this for every generation job route (A-ISO-1, routes.require_job_access);
the host plan routes share the same rule through this module, whose one predicate is the
model-layer `active_assignment_filter` (clinic + status + live episode).
"""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.messages import MessageKey, get_message
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.rehab_plan import RehabPlan


def doctor_treats_patient(db: Session, doctor_id: int, patient_id: int, clinic_id: int) -> bool:
    return (
        db.query(DoctorPatient)
        .filter(active_assignment_filter(doctor_id=doctor_id, patient_id=patient_id, clinic_id=clinic_id))
        .first()
        is not None
    )


def doctor_holds_plan(db: Session, doctor_id: int, plan: RehabPlan, clinic_id: int) -> bool:
    """May `doctor_id` approve, edit or steer `plan`?

    A plan written for a patient: the doctor who treats that patient now (the
    author included only while still assigned). rehab_plans.patient_id is NOT
    NULL, so the patient-less branch is defensive only: it admits the author,
    as the engine's job routes admit the creator of an unlinked job.
    """
    if plan.patient_id is None:
        return plan.doctor_id == doctor_id
    return doctor_treats_patient(db, doctor_id, plan.patient_id, clinic_id)


def assigned_doctor_plan(
    db: Session, doctor_id: int, plan_id: int, clinic_id: int, *, for_update: bool = False
) -> RehabPlan:
    """The plan in this clinic whose patient `doctor_id` actively treats; 404 otherwise.

    404 rather than 403 for a plan the doctor does not treat, as these routes
    answered before, so the response does not confirm another patient's plan.
    """
    query = db.query(RehabPlan).filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
    if for_update:
        query = query.populate_existing().with_for_update()
    plan = query.first()
    if plan is None or not doctor_holds_plan(db, doctor_id, plan, clinic_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=get_message(MessageKey.PLAN_NOT_FOUND_OR_NOT_ASSIGNED),
        )
    return plan
