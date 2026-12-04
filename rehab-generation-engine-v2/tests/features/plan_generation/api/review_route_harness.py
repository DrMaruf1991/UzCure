"""SQLite harness for the doctor's review routes (read, edit, approve, reject).

The real router, the production error envelope, the real job repository and
the real use cases. Only the plan writer's relational persistence (rehab_plans,
phases, tasks: PostgreSQL in the gate) is replaced by a recorder, so the
approval decision itself runs exactly as the web client meets it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - registers every mapper the job tables refer to
from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.db.database import Base, get_db
from app.features.plan_generation.api.routes import router
from app.features.plan_generation.application.ports import PlanWriteResult
from app.models.doctor_patient import DoctorPatient
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests.fixture_schema import create_tables

DOCTOR_ID = 7
CLINIC_ID = 11


class RecordingPlanWriter:
    """Stands in for SqlPlanWriter; records what approval would persist."""

    written: list[dict[str, Any]] = []

    def __init__(self, db, commit_on_write: bool = True):
        self._db = db

    async def review_media_authority(self, result):
        from app.features.plan_generation.application.media_binding import (
            project_media_authority,
        )

        return project_media_authority(result)

    async def write_approved_plan(self, *, job_id, doctor_id, clinic_id, result_json, approved_by_id):
        RecordingPlanWriter.written.append(result_json)
        return PlanWriteResult(
            plan_id=501,
            patient_id=0,
            phase_count=len(result_json.get("phases") or []),
            exercise_count=0,
            medication_count=0,
            daily_task_count=0,
            output_language="en",
        )


def build(monkeypatch):
    """(client, session factory). The caller disposes nothing: in-memory."""
    monkeypatch.setattr(
        "app.features.plan_generation.api.routes.schedule_job", lambda job_id, payload: None
    )
    monkeypatch.setattr(
        "app.features.plan_generation.api.routes.SqlPlanWriter", RecordingPlanWriter
    )
    RecordingPlanWriter.written = []
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine,
        [
            PlanGenerationEpisode.__table__,
            PlanGenerationJob.__table__,
            PlanGenerationEvent.__table__,
            PlanGenerationCall.__table__,
            DoctorPatient.__table__,
            # Approving, rejecting or cancelling a job closes its notices (E1-7).
            Base.metadata.tables["notifications"],
        ],
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def _db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    from app.core.exception_handler import register_exception_handlers
    from app.features.plan_generation.api.exception_handlers import register

    register_exception_handlers(app)
    register(app)
    app.include_router(router, prefix="/api/plans")
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[require_verified_doctor()] = lambda: SimpleNamespace(
        id=DOCTOR_ID, role="doctor", full_name="Dr Test"
    )
    app.dependency_overrides[get_current_clinic_id] = lambda: CLINIC_ID
    return TestClient(app), factory


def add_job(factory, *, job_id: str, result: dict | None, status: str = "succeeded", **extra) -> None:
    # S2 (v1218): a settled row carries the outcome its writer computes from the result;
    # the harness settles it the same way unless a test states one (it served null).
    if "outcome" not in extra:
        from app.features.plan_generation.application.generation_outcome import generation_outcome

        extra["outcome"] = generation_outcome(status, result)
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id=job_id,
                doctor_id=DOCTOR_ID,
                clinic_id=CLINIC_ID,
                patient_id=extra.pop("patient_id", None),
                request_payload=extra.pop("request_payload", {"output_language": "en"}),
                request_hash=extra.pop("request_hash", f"h-{job_id}"),
                status=status,
                progress_step=extra.pop("progress_step", "done"),
                result_json=result,
                attempt_count=1,
                completed_at=datetime.now(timezone.utc) if status != "running" else None,
                **extra,
            )
        )
        db.commit()


def plan(**overrides) -> dict:
    """A three-layer result every approval gate accepts."""
    body = {
        "plan_metadata": {
            "patient_id": "1",
            "patient_name": "",
            "diagnosis_short": "Knee osteoarthritis",
            "start_date": "2026-09-21",
            "total_duration_weeks": 4,
            "post_discharge_cap_weeks": 2,
            "post_discharge_note": "Continue at home",
        },
        "diet_plan": {
            "tailored_for": [],
            "recommended_foods": [],
            "foods_to_avoid": [],
            "supplements": [],
            "additional_recommendations": [],
        },
        "actions": {"approve_button": "Approve", "edit_button": "Edit", "reject_button": "Reject"},
        "verdict": "proceed",
        "phases": [
            {
                "phase_number": 1,
                "phase_name": "Early",
                "duration": "Week 1-4",
                "goal": "Reduce pain",
                "exercises": [{"name": "Seated knee extension", "sets": 3, "reps": 12,
                               "days_per_week": 5}],
            }
        ],
        "medication_schedule": [],
        "drug_interactions": [],
        "safety_alerts": [{"alert": "Stop if the knee swells", "detail": "New swelling ends the session."}],
        "__meta": {"safety": {"pipeline": "three-layer", "media_bindings": []}},
    }
    body.update(overrides)
    return body


def dispositions_for(job: dict) -> list[dict]:
    """One acknowledgement per finding row the job read shows the doctor."""
    result = job["result"] or {}
    rows = [row for row in result.get("safety_alerts") or [] if isinstance(row, dict)]
    rows += [row for row in result.get("findings") or [] if isinstance(row, dict)]
    return [{"finding_id": row["finding_id"], "disposition": "acknowledged"} for row in rows if row.get("finding_id")]
