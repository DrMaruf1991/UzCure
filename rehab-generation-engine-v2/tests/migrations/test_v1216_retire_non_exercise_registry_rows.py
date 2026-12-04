"""F-04: the 9 owner-retired non-exercise identities are never offered, and stay as history."""

from __future__ import annotations

import csv
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.audit_log import AuditLog
from app.models.exercise_library import ExerciseLibrary
from app.scripts.check_canonical_registry_integrity import CATALOGUE_BASELINES, inspect_registry
from tests.fixture_schema import create_tables

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "v1216", ROOT / "alembic/versions/v1216_retire_non_exercise_registry_rows.py"
)
v1216 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v1216)


def _retired_file() -> list[str]:
    with (ROOT / "data/registry-import/exercise_registry_retired.csv").open(encoding="utf-8-sig", newline="") as f:
        return [r["ExerciseID"] for r in csv.DictReader(f)]


def test_the_retired_list_is_one_list():
    assert tuple(_retired_file()) == v1216.RETIRED_IDS
    assert len(v1216.RETIRED_IDS) == 9
    assert "exercise_registry_retired.csv" in CATALOGUE_BASELINES
    with (ROOT / "data/registry-import/exercise_registry_v5_2461.csv").open(encoding="utf-8-sig", newline="") as f:
        catalogue = {r["ExerciseID"] for r in csv.DictReader(f)}
    assert len(catalogue) == 2461 and set(v1216.RETIRED_IDS) <= catalogue  # history kept


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_tables(engine, ExerciseLibrary)
    create_tables(engine, AuditLog)
    Session = sessionmaker(bind=engine)
    with Session() as s:
        for eid in (*v1216.RETIRED_IDS, "KEEP_EXERCISE_001"):
            s.add(ExerciseLibrary(exercise_id=eid, canonical_name=eid.title(), specialty="cardiac",
                                  safety_level="low", default_sets="3", is_active=True, approval_status="approved",
                                  version=1))
        s.commit()
    yield engine, Session
    engine.dispose()


def _upgrade(engine):
    with engine.begin() as conn:
        v1216.op = Operations(MigrationContext.configure(conn))
        v1216.upgrade()


def _offerable(Session):
    with Session() as s:
        return set(s.scalars(select(ExerciseLibrary.exercise_id).where(*ExerciseLibrary.offerable())))


def test_before_the_migration_all_nine_are_offered(db):
    engine, Session = db
    assert set(v1216.RETIRED_IDS) <= _offerable(Session)


def test_migration_retires_exactly_the_nine_keeping_history_and_is_idempotent(db):
    engine, Session = db
    _upgrade(engine)
    assert _offerable(Session) == {"KEEP_EXERCISE_001"}
    with Session() as s:
        for row in s.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id.in_(v1216.RETIRED_IDS)):
            assert row.is_active is False and row.approval_status == "approved"  # approval history kept
            assert row.version == 2 and row.updated_by == v1216.MARK
            assert row.default_sets == "3" and row.safety_level == "low"  # no clinical value edited
        assert s.query(AuditLog).filter_by(event_type="registry.exercise.retired").count() == 9
    _upgrade(engine)
    with Session() as s:
        assert s.query(AuditLog).count() == 9
        assert {r.version for r in s.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id.in_(v1216.RETIRED_IDS))} == {2}


def test_integrity_check_requires_retired_rows_inactive():
    source = [{"ExerciseID": eid} for eid in v1216.RETIRED_IDS]

    def rows(active):
        return [SimpleNamespace(exercise_id=eid, is_active=active, approval_status="approved", display_name={},
                                video_url=None, video_status=None) for eid in v1216.RETIRED_IDS]

    retired = frozenset(v1216.RETIRED_IDS)
    active = inspect_registry(rows(True), source, [], "", retired_ids=retired)["errors"]
    assert {e["kind"] for e in active} == {"retired_exercise_active"} and len(active) == 9
    assert inspect_registry(rows(False), source, [], "", retired_ids=retired)["errors"] == []
