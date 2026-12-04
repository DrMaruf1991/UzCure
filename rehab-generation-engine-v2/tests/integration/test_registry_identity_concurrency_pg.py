"""Real two-session registry writes: own random schema, no provider calls."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from app.models.exercise_library import ExerciseLibrary
from tests.fixture_schema import create_tables


# F-07: one PostgreSQL variable, TEST_DATABASE_URL; the registry is built in its own schema of the
# conftest's per-module scratch database (pg_scratch_database), never the shared one.
@pytest.fixture
def registry_engine(pg_scratch_database):
    url = pg_scratch_database
    admin = create_engine(url)
    schema = "registry_race_" + uuid4().hex
    with admin.begin() as conn:
        name = conn.execute(text("select current_database()")).scalar_one()
        assert "test" in name, name
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema},public"},
                           execution_options={"schema_translate_map": {None: schema}})
    try:
        create_tables(engine, ExerciseLibrary)
        assert "exercise_library" in inspect(engine).get_table_names(schema=schema)
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def row(identifier, level, specialty="synthetic"):
    return ExerciseLibrary(exercise_id=identifier, canonical_name="Synthetic concurrency movement",
                           specialty=specialty, safety_level=level, is_active=True,
                           approval_status="approved")


def test_conflicting_concurrent_writes_wait_then_refuse(registry_engine):
    second_started, second_done = Event(), Event()
    pid, errors = [], []

    def second():
        with Session(registry_engine) as db:
            pid.append(db.execute(text("select pg_backend_pid()")).scalar_one())
            second_started.set()
            try:
                db.add(row("RACE_B", "high"))
                db.commit()
            except Exception as exc:
                errors.append(str(exc))
                db.rollback()
            finally:
                second_done.set()

    with ThreadPoolExecutor(max_workers=1) as executor, Session(registry_engine) as first:
        first.add(row("RACE_A", "low"))
        first.flush()
        future = executor.submit(second)
        assert second_started.wait(5)
        waiting = False
        deadline = time.monotonic() + 5
        while not second_done.is_set() and time.monotonic() < deadline:
            with registry_engine.connect() as observer:
                waiting = observer.execute(text("SELECT EXISTS (SELECT 1 FROM pg_locks WHERE pid=:pid AND NOT granted)"), {"pid": pid[0]}).scalar_one()
            if waiting:
                break
            time.sleep(.01)
        first.commit()
        future.result(timeout=10)
    with Session(registry_engine) as db:
        ids = {r.exercise_id for r in db.query(ExerciseLibrary).all()}
    assert ids == {"RACE_A"}, f"conflicting transactions both committed: {ids}; errors={errors}"
    assert waiting, "second registry writer did not wait for the first transaction"
    assert any("REGISTRY_IDENTITY_CONFLICT" in error for error in errors)


def test_cross_specialty_and_same_level_variants_still_commit(registry_engine):
    with Session(registry_engine) as db:
        db.add(row("SAME_A", "low")); db.commit()
        db.add(row("SAME_B", "low")); db.commit()
        db.add(row("OTHER", "high", "another_synthetic")); db.commit()
        assert db.query(ExerciseLibrary).count() == 3


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_registry_writes_refuse_stale_snapshot_isolation(registry_engine, isolation):
    with Session(registry_engine.execution_options(isolation_level=isolation)) as db:
        db.add(row("STALE", "low"))
        with pytest.raises(ValueError, match="READ COMMITTED"):
            db.flush()
        db.rollback()
    with Session(registry_engine) as db:
        assert db.query(ExerciseLibrary).count() == 0


def test_only_identity_edits_take_the_registry_transaction_lock(registry_engine):
    with Session(registry_engine) as db:
        db.add(row("EDIT", "low")); db.commit()
        exercise = db.query(ExerciseLibrary).one()
        exercise.times_used = 7
        exercise.video_status = "placeholder"
        db.flush()
        probe = text("SELECT count(*) FROM pg_locks WHERE pid=pg_backend_pid() AND locktype='advisory' AND classid=1380271954 AND objid=31")
        assert db.execute(probe).scalar_one() == 0
        exercise.safety_level = "moderate"
        db.flush()
        assert db.execute(probe).scalar_one() == 1
        db.commit()
