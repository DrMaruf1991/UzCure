"""Every job route re-checks the caller's CURRENT doctor-patient assignment
(A-ISO-1). Only enqueue and the receipt route did (routes.py:307, 436); a
doctor unassigned after generating could still read, approve and deliver."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - registers every mapper DoctorPatient refers to
from app.api.deps import get_current_clinic_id, require_verified_doctor
from app.db.database import Base, get_db
from app.features.plan_generation.api import routes
from app.models.doctor_patient import DoctorPatient
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_episode import PlanGenerationEpisode

# The media routes run assert_patient_access themselves (media_routes.py) and
# also serve patients. Exempt by name, so a new {job_id} route in any module
# included here is still caught.
_CHECKS_ITS_OWN_PATIENT = {"preview_video", "confirm_video", "video_content"}


def _job(job_id: str, *, doctor_id: int = 7, clinic_id: int = 11) -> PlanGenerationJob:
    return PlanGenerationJob(
        id=job_id,
        doctor_id=doctor_id,
        clinic_id=clinic_id,
        patient_id=5,
        request_payload={"output_language": "en"},
        request_hash=job_id,
        status="succeeded",
        progress_step="done",
    )


def _assign(factory) -> None:
    with factory() as db:
        db.add(
            DoctorPatient(
                clinic_id=11, patient_id=5, doctor_id=7, role="specialist", status="active"
            )
        )
        db.commit()


@pytest.fixture
def api():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(
        engine,
        tables=[
            PlanGenerationEpisode.__table__,
            PlanGenerationJob.__table__,
            PlanGenerationEvent.__table__,
            PlanGenerationCall.__table__,
            DoctorPatient.__table__,
        ],
    )
    with engine.begin() as c:
        # Only the columns require_plan_access reads.
        c.execute(
            text("CREATE TABLE rehab_plans (id INTEGER PRIMARY KEY, clinic_id INT, patient_id INT)")
        )
        c.execute(text("INSERT INTO rehab_plans VALUES (9, 11, 5)"))
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        db.add(_job("assigned-job"))
        db.commit()

    def _db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI()
    app.include_router(routes.router, prefix="/api/plans")
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[require_verified_doctor()] = lambda: SimpleNamespace(
        id=7, role="doctor"
    )
    app.dependency_overrides[get_current_clinic_id] = lambda: 11
    yield TestClient(app), factory
    engine.dispose()


def test_a_doctor_no_longer_assigned_to_the_patient_cannot_read_the_job(api):
    client, factory = api
    assert client.get("/api/plans/jobs/assigned-job").status_code == 403
    _assign(factory)
    assert client.get("/api/plans/jobs/assigned-job").status_code == 200


def test_another_doctors_or_clinics_job_is_not_found_rather_than_forbidden(api):
    """A 403 would confirm that the job exists. Only the caller's own job
    reaches the assignment check."""
    client, factory = api
    with factory() as db:
        db.add_all([_job("other-doctor", doctor_id=8), _job("other-clinic", clinic_id=12)])
        db.commit()
    assert client.get("/api/plans/jobs/other-doctor").status_code == 404
    assert client.get("/api/plans/jobs/other-clinic").status_code == 404
    assert client.get("/api/plans/jobs/assigned-job").status_code == 403


def test_cancelling_an_unknown_job_is_not_found(api):
    client, _ = api
    assert client.delete("/api/plans/jobs/no-such-job").status_code == 404


def test_a_delivery_refuses_a_doctor_no_longer_assigned_to_the_plans_patient(api, monkeypatch):
    client, factory = api

    class _Delivers:
        def __init__(self, writer):
            pass

        async def execute(self, request):
            return SimpleNamespace(
                plan_id=request.plan_id,
                patient_id=5,
                delivered_at=datetime(2026, 9, 12, tzinfo=timezone.utc),
                visibility_max_phase=1,
                replayed=True,
            )

    monkeypatch.setattr(routes, "DeliverPlanUseCase", _Delivers)
    assert client.post("/api/plans/9/deliver").status_code == 403
    _assign(factory)
    assert client.post("/api/plans/9/deliver").status_code == 200


def test_every_job_route_rechecks_the_current_assignment():
    unguarded = []
    for route in routes.router.routes:
        if "{job_id}" not in getattr(route, "path", ""):
            continue
        if route.endpoint.__name__ in _CHECKS_ITS_OWN_PATIENT:
            continue
        if routes.require_job_access not in {d.call for d in route.dependant.dependencies}:
            unguarded.append(route.path)
    assert not unguarded, unguarded


def test_a_delivery_rechecks_the_assignment_of_the_plans_patient():
    deliver = next(
        r for r in routes.router.routes if getattr(r, "path", "") == "/{plan_id}/deliver"
    )
    assert routes.require_plan_access in {d.call for d in deliver.dependant.dependencies}
