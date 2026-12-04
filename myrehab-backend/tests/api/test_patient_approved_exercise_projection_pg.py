"""Actual approval/Patient HTTP contract on dedicated PostgreSQL, no providers."""

from __future__ import annotations

import copy
import json
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from pathlib import Path

import pytest

from app.api.deps import get_current_clinic_id, get_current_user, require_patient
from app.main import app
from app.models.patient import Patient
from app.models.plan_exercise import PlanExercise
from app.models.plan_generation_job import PlanGenerationJob
from app.models.rehab_plan import RehabPlan
from tests.features.plan_generation.api import test_approval as approval

_disable_rate_limit = approval._disable_rate_limit
_seed_fk_targets = approval._seed_fk_targets
client = approval.client
db_session = approval.db_session

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///"),
        reason="Dedicated Postgres required",
    ),
]

CRITERION = (
    "Sits unsupported for five minutes; the recorded clinician restriction remains satisfied."
)
CLINICAL = {
    "instructions": "Recorded exact instruction / Точная инструкция / Aniq ko'rsatma / Аниқ кўрсатма",
    "contraindications": "Do not perform if resting blood pressure is above 160/100 or after a fall in the last 24 hours.",
    "precautions": "Use the recorded supported position.",
    "duration_minutes": 17,
    "days_per_week": 4,
    "rest_seconds": 73,
    "intensity": "Recorded intensity only.",
    "laterality": "left",
    "weight_bearing": "Recorded restriction only.",
    "assistance_level": "supervised",
    "monitoring": "Recorded symptom monitoring only.",
    "progression": "Only the recorded clinician progression criterion.",
    "regression": "Apply the recorded reduction criterion.",
    "notes": "Separate reviewed contextual note.",
    "hold_seconds": 0,
    "stop_if_pain_exceeds": 0,
}


def _activate_and_become_patient(client, db, *, duplicate=False):
    job_id = approval._seed_current_job(db)
    job = db.get(PlanGenerationJob, job_id)
    draft = copy.deepcopy(job.result_json)
    draft["phases"][0]["entry_criteria"] = CRITERION
    draft["phases"][0]["exercises"][0].update(CLINICAL, sets=None, reps=None)
    if duplicate:
        other = copy.deepcopy(draft["phases"][0]["exercises"][0])
        other.update(
            instructions="Second identically named movement instruction.",
            rest_seconds=91,
            contraindications="Second movement has a distinct restriction.",
        )
        draft["phases"][0]["exercises"].append(other)
        draft["__meta"]["exercise_provenance"].append(
            {
                "phase_number": 1,
                "index": 1,
                "exercise_id": "ORTHO_OTHER_003",
                "origin": "registry",
                "ai_suggested": False,
                "evidence_pmids": [],
            }
        )
    # This is a manually seeded projection fixture, not generated clinical output.
    # Supply presentation prerequisites only after its clinical fields are final.
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
    from app.features.plan_generation.application.presentation_authority import active_contract
    draft = current_presentations(draft)
    job.result_json = draft
    db.commit()
    reply = client.post(
        f"/api/plans/jobs/{job_id}/approve-activate",
        json={
            "expected_patient_id": 1,
            "expected_edit_count": 0,
            "expected_master_revision": active_contract(draft)[0]["revision"],
        },
    )
    assert reply.status_code == 201, reply.text
    plan_id = reply.json()["plan_id"]
    db.expire_all()
    plan = db.get(RehabPlan, plan_id)
    assert plan.is_approved and plan.status == "delivered"
    patient = db.get(Patient, plan.patient_id)
    subject = SimpleNamespace(
        id=patient.user_id,
        user_id=patient.user_id,
        role="patient",
        is_active=True,
        phone_verified=True,
    )
    app.dependency_overrides[get_current_user] = lambda: subject
    app.dependency_overrides[require_patient()] = lambda: subject
    return plan_id, draft


def test_patient_http_preserves_full_approved_current_exercise_without_future_content(
    client, db_session
):
    plan_id, draft = _activate_and_become_patient(client, db_session, duplicate=True)
    reply = client.get(f"/api/plans/my/current?plan_id={plan_id}")
    assert reply.status_code == 200, reply.text
    wire = reply.json()["plan"]
    rows = (
        db_session.query(PlanExercise)
        .filter_by(plan_id=plan_id)
        .order_by(PlanExercise.sort_order)
        .all()
    )
    assert rows[0].exercise_description == CLINICAL["instructions"]
    assert rows[0].contraindications == CLINICAL["contraindications"]
    assert rows[0].duration_minutes == 17 and rows[0].days_per_week == 4
    assert len(wire["exercises"]) == 2
    for index, expected in enumerate(draft["phases"][0]["exercises"]):
        for field in CLINICAL:
            assert wire["exercises"][index].get(field) == expected[field], (index, field)
    assert wire["exercises"][0]["sets"] is None and wire["exercises"][0]["reps"] is None
    assert wire["phases"][1]["locked"] is True
    assert "exercises" not in wire["phases"][1]
    assert "Heel slides" not in str(wire["exercises"])
    if artifact := os.environ.get("PATIENT_PROJECTION_RESPONSE_PATH"):
        Path(artifact).write_text(
            json.dumps(reply.json(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    app.dependency_overrides[get_current_clinic_id] = lambda: 99999
    assert client.get(f"/api/plans/my/current?plan_id={plan_id}").status_code == 404


def test_patient_http_keeps_the_phase_entry_sentence_whole(client, db_session):
    """The readiness review was removed on 2026-10-01: the entry criterion is
    served whole in its own phase, and no readiness list is derived from it."""
    plan_id, _ = _activate_and_become_patient(client, db_session)
    reply = client.get(f"/api/plans/my/current?plan_id={plan_id}")
    assert reply.status_code == 200, reply.text
    wire = reply.json()["plan"]
    assert wire["phases"][0]["entry_criteria"] == CRITERION
    assert "start_readiness_criteria" not in wire


@pytest.mark.parametrize("started", [False, True])
def test_patient_http_start_date_is_only_the_recorded_actual_start(client, db_session, started):
    plan_id, _ = _activate_and_become_patient(client, db_session)
    plan = db_session.get(RehabPlan, plan_id)
    actual_start = datetime(2026, 9, 1, 12, 30, tzinfo=timezone.utc) if started else None
    plan.actual_start_date = actual_start
    if started:
        plan.status = "active"
    db_session.commit()
    reply = client.get(f"/api/plans/my/current?plan_id={plan_id}")
    assert reply.status_code == 200, reply.text
    got = reply.json()["plan"]["start_date"]
    assert (
        got is None
        if actual_start is None
        else datetime.fromisoformat(got.replace("Z", "+00:00")) == actual_start
    )
