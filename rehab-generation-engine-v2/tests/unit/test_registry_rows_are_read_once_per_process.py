"""The offerable registry is read once per process per registry state (candidate 39, 2026-10-18).

Staging job 1a956aa8 read all 2,461 rows with their text on every generation (rows_ms 802.6);
the host gate f35136c6 measured match_exercises at 0.9-1.9 s per job against 0.13 s on the
legacy pool and the concurrency gate's fifth submission waited past A-LAT-1's 5 s. The cache
is keyed by the engine and by a fingerprint of every offerable (exercise_id, version,
updated_at): a changed, added or withdrawn row is a fresh read; another engine never shares."""
from __future__ import annotations

import asyncio
import datetime as dt

import sqlalchemy as sa
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.infrastructure import registry_search_document as rsd
from app.features.plan_generation.infrastructure.registry_search_document import SqlRegistryRowSource
from app.models.exercise_library import ExerciseLibrary as Exercise
from tests.fixture_schema import copy_tables, create_tables, sqlite_portable
from tests.unit.test_registry_target_coverage import row


def _engine():
    engine = sa.create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    create_tables(engine, sqlite_portable(copy_tables(sa.MetaData(), Exercise)))
    return engine


def _stats():
    return dict(rsd.ROWS_CACHE_STATS)


def test_a_second_source_on_the_same_registry_state_is_served_from_the_process_cache():
    engine = _engine()
    with Session(engine) as db:
        db.add_all([row("A_001", ["knee_oa"], name="Alpha"), row("B_001", [], name="Beta")]); db.commit()
        before = _stats()
        first = asyncio.run(SqlRegistryRowSource(db).rows())
        second_source = SqlRegistryRowSource(db)
        second = asyncio.run(second_source.rows())
        after = _stats()
        assert [r.exercise_id for r in first] == [r.exercise_id for r in second] == ["A_001", "B_001"]
        assert after["misses"] == before["misses"] + 1 and after["hits"] == before["hits"] + 1
        assert second_source.rows_source == "process_cache"
        assert second_source.identity_report() is not None, "the identity report travels with the cached rows"


def test_any_registry_change_is_a_fresh_read():
    engine = _engine()
    with Session(engine) as db:
        db.add_all([row("A_001", ["knee_oa"], name="Alpha"), row("B_001", [], name="Beta")]); db.commit()
        asyncio.run(SqlRegistryRowSource(db).rows())
        # an edit (version/updated_at move)
        a = db.get(Exercise, "A_001") if hasattr(Exercise, "__table__") and False else db.query(Exercise).filter_by(exercise_id="A_001").one()
        a.version = (a.version or 1) + 1
        a.updated_at = dt.datetime(2026, 10, 18, 1, 0, tzinfo=dt.timezone.utc)
        a.canonical_name = "Alpha edited"
        db.commit()
        before = _stats()
        edited = SqlRegistryRowSource(db)
        rows = asyncio.run(edited.rows())
        assert edited.rows_source == "database" and _stats()["misses"] == before["misses"] + 1
        assert [r.canonical_name for r in rows][0] == "Alpha edited"
        # a withdrawal (the offerable set shrinks)
        b = db.query(Exercise).filter_by(exercise_id="B_001").one(); b.is_active = False; db.commit()
        withdrawn = SqlRegistryRowSource(db)
        assert [r.exercise_id for r in asyncio.run(withdrawn.rows())] == ["A_001"] and withdrawn.rows_source == "database"
        # the same state again: served from the cache, and the stale entries are bounded
        again = SqlRegistryRowSource(db)
        assert [r.exercise_id for r in asyncio.run(again.rows())] == ["A_001"] and again.rows_source == "process_cache"
        assert len(rsd._ROWS_BY_ENGINE[engine]) <= rsd._ROWS_CACHE_ENTRIES_PER_ENGINE


def test_another_engine_never_shares_the_cache():
    one, two = _engine(), _engine()
    with Session(one) as a, Session(two) as b:
        a.add(row("A_001", [], name="Alpha one")); a.commit()
        b.add(row("A_001", [], name="Alpha two")); b.commit()
        asyncio.run(SqlRegistryRowSource(a).rows())
        other = SqlRegistryRowSource(b)
        rows = asyncio.run(other.rows())
        assert other.rows_source == "database" and rows[0].canonical_name == "Alpha two"


def test_concurrent_first_readers_share_one_read(tmp_path):
    """Gate a90947f1: the first three of five concurrent jobs each read the whole registry
    in parallel before any entry existed. Single flight: one reads, the others wait and hit.
    A file-backed SQLite with one connection per thread: the in-memory StaticPool shares a
    single connection across threads and a concurrent fingerprint read on it is undefined."""
    import threading
    engine = sa.create_engine(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
    create_tables(engine, sqlite_portable(copy_tables(sa.MetaData(), Exercise)))
    with Session(engine) as seed:
        seed.add_all([row("A_001", [], name="Alpha"), row("B_001", [], name="Beta")]); seed.commit()
    # the first read is made slow so the three readers really contend
    import time
    from app.core import registry_identity as ri
    real = ri.identity_report
    def slow(rows_iter):
        time.sleep(0.4)
        return real(rows_iter)
    import pytest
    mp = pytest.MonkeyPatch(); mp.setattr(ri, "identity_report", slow)
    before = _stats()
    barrier = threading.Barrier(3)
    sources, results = [], []

    def reader():
        with Session(engine) as db:
            source = SqlRegistryRowSource(db); sources.append(source)
            barrier.wait()
            results.append([r.exercise_id for r in asyncio.run(source.rows())])

    threads = [threading.Thread(target=reader) for _ in range(3)]
    for th in threads: th.start()
    for th in threads: th.join()
    mp.undo()
    after = _stats()
    assert all(r == ["A_001", "B_001"] for r in results) and len(results) == 3
    assert after["misses"] == before["misses"] + 1, "one read for three concurrent readers"
    assert after["hits"] == before["hits"] + 2 and after["waited"] == before["waited"] + 2
    assert sorted(s.rows_source for s in sources) == ["database", "process_cache", "process_cache"]


def test_the_dispatcher_warms_the_registry_so_the_first_job_reads_it_from_the_cache(monkeypatch):
    """Gate 16d10e35: the first reader in each process paid the full read; the warm-up at
    dispatcher start takes it instead (worker._warm_registry_rows)."""
    from app.features.plan_generation.jobs import worker
    engine = _engine()
    with Session(engine) as seed:
        seed.add_all([row("A_001", [], name="Alpha"), row("B_001", [], name="Beta")]); seed.commit()
    monkeypatch.setattr(worker, "SessionLocal", lambda: Session(engine))
    before = _stats()
    asyncio.run(worker._warm_registry_rows())
    assert _stats()["misses"] == before["misses"] + 1
    with Session(engine) as db:
        first_job = SqlRegistryRowSource(db)
        assert [r.exercise_id for r in asyncio.run(first_job.rows())] == ["A_001", "B_001"]
        assert first_job.rows_source == "process_cache"


def test_a_raw_sql_text_edit_is_a_fresh_read():
    """Fable C41 F12: v1226/v1227 edit the English instruction with raw SQL (jsonb_set) and move
    neither version nor updated_at; the fingerprint carries a digest of the texts."""
    engine = _engine()
    with Session(engine) as db:
        db.add(row("A_001", [], name="Alpha", instructions={"en": "Lift 4 inches."})); db.commit()
        asyncio.run(SqlRegistryRowSource(db).rows())
        db.execute(sa.text("update exercise_library set instructions = :i where exercise_id = 'A_001'"), {"i": '{"en": "Lift 10 cm."}'}); db.commit()
        again = SqlRegistryRowSource(db)
        rows = asyncio.run(again.rows())
        assert again.rows_source == "database"
        assert rows[0].instruction_en == "Lift 10 cm."
