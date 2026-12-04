"""No clinical progress is invented from elapsed time or terminal status."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.models.plan_generation_event import PlanGenerationEvent
from app.features.plan_generation.infrastructure.clinical_stages import (
    CLINICAL_STAGE_ORDER,
    advance_clinical_stage,
    finish_clinical_stage,
    clinical_stages,
)
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    create_tables(engine, PlanGenerationEvent)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_ten_actual_boundaries_and_success_record(db):
    assert clinical_stages(db, "job") == []
    for index, stage in enumerate(CLINICAL_STAGE_ORDER):
        advance_clinical_stage(db, "job", stage)
        db.commit()
        rows = clinical_stages(db, "job")
        assert len(rows) == 10
        assert [r["state"] for r in rows] == ["done"] * index + ["active"] + ["pending"] * (
            9 - index
        )
    finish_clinical_stage(db, "job", "succeeded")
    db.commit()
    assert all(r["state"] == "done" and r["completed_at"] for r in clinical_stages(db, "job"))


def test_failure_replay_and_legacy_success_cannot_fabricate_work(db):
    finish_clinical_stage(db, "legacy", "succeeded")
    db.commit()
    assert clinical_stages(db, "legacy") == []
    for stage in CLINICAL_STAGE_ORDER[:2]:
        advance_clinical_stage(db, "job", stage)
        db.commit()
    advance_clinical_stage(db, "job", "prepare_case")
    db.commit()
    finish_clinical_stage(db, "job", "failed")
    db.commit()
    rows = clinical_stages(db, "job")
    assert rows[0]["state"] == "done" and rows[1]["state"] == "failed"
    assert all(r["state"] == "pending" and not r["completed_at"] for r in rows[2:])
    advance_clinical_stage(db, "job", "assess_patient_context")
    db.commit()
    assert clinical_stages(db, "job")[1]["state"] == "active"


def test_actual_repair_is_an_optional_boundary_within_verification(db):
    advance_clinical_stage(db, "job", "verify_complete_artifact")
    db.commit()
    advance_clinical_stage(db, "job", "repair_rejected_artifact_paths")
    db.commit()
    rows = clinical_stages(db, "job")
    assert len(rows) == 11 and sum(r["state"] == "active" for r in rows) == 1
    assert rows[7]["state"] == "done"
    assert rows[8]["id"] == "repair_rejected_artifact_paths"
    assert rows[8]["state"] == "active"
    assert not any(r["id"] == "recheck_repaired_artifact_paths" for r in rows)


def test_clinical_hold_completes_only_the_gate_that_actually_ran(db):
    for stage in CLINICAL_STAGE_ORDER[:3]:
        advance_clinical_stage(db, "job", stage)
        db.commit()
    finish_clinical_stage(db, "job", "needs_clinician_input")
    db.commit()
    rows = clinical_stages(db, "job")
    assert [r["state"] for r in rows] == ["done"] * 3 + ["pending"] * 7


def test_only_newly_declared_queued_jobs_have_ten_pending_rows(db):
    from app.features.plan_generation.infrastructure.job_repo import _add_event

    db.add(
        PlanGenerationEvent(
            job_id="legacy", from_state="new", to_state="queued", event_type="enqueued", meta={}
        )
    )
    _add_event(db, job_id="new", from_state="new", to_state="queued", event_type="enqueued")
    db.commit()
    assert clinical_stages(db, "legacy") == []
    rows = clinical_stages(db, "new")
    assert len(rows) == 10
    assert all(
        row["state"] == "pending" and row["started_at"] is None and row["completed_at"] is None
        for row in rows
    )
    advance_clinical_stage(db, "new", "prepare_case")
    db.commit()
    assert [row["state"] for row in clinical_stages(db, "new")] == ["active"] + ["pending"] * 9
