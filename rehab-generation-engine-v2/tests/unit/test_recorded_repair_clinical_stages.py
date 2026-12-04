"""Actual repair boundaries remain visible without inventing optional work."""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.models.plan_generation_event import PlanGenerationEvent
from app.features.plan_generation.infrastructure.clinical_stages import (
    advance_clinical_stage, clinical_stages, finish_clinical_stage,
)
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    create_tables(engine, PlanGenerationEvent)
    with Session(engine) as session:
        yield session
    engine.dispose()


def advance(db, stage):
    advance_clinical_stage(db, "job", stage)
    db.commit()
    return {row["id"]: row for row in clinical_stages(db, "job")}


def test_recorded_repair_and_recheck_are_visible_in_verification_order(db):
    initial = advance(db, "verify_complete_artifact")
    assert len(initial) == 10
    rows = advance(db, "repair_rejected_artifact_paths")
    assert "repair_rejected_artifact_paths" in rows
    assert rows["verify_complete_artifact"]["state"] == "done"
    assert rows["repair_rejected_artifact_paths"]["state"] == "active"
    assert len(rows) == 11 and "recheck_repaired_artifact_paths" not in rows
    rows = advance(db, "recheck_repaired_artifact_paths")
    assert rows["repair_rejected_artifact_paths"]["state"] == "done"
    assert rows["recheck_repaired_artifact_paths"]["state"] == "active"
    assert list(rows).index("repair_rejected_artifact_paths") < list(rows).index("recheck_repaired_artifact_paths") < list(rows).index("bind_demonstrations")
    rows = advance(db, "bind_demonstrations")
    assert rows["recheck_repaired_artifact_paths"]["state"] == "done"
    assert len(rows) == 12
    assert all(row["timing_complete"] for row in rows.values())


def test_failed_repair_has_actual_terminal_boundary_without_invented_recheck(db):
    advance(db, "verify_complete_artifact")
    advance(db, "repair_rejected_artifact_paths")
    finish_clinical_stage(db, "job", "failed")
    db.commit()
    rows = {row["id"]: row for row in clinical_stages(db, "job")}
    assert rows["repair_rejected_artifact_paths"]["state"] == "failed"
    assert rows["repair_rejected_artifact_paths"]["completed_at"]
    assert "recheck_repaired_artifact_paths" not in rows
    assert rows["bind_demonstrations"]["state"] == "pending"
