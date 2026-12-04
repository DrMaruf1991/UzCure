"""DB-2 / W6-f / OM-23 / OM-24 / F-07 / L-35 / HX L-34: the checkpoint is one row per entry.

Decision (ledger/decisions.md DB-2): per-stage rows; polls never decrypt stage payloads. Measured on
staging: 36 locked transactions and 18 full re-encryptions of the checkpoint document per job, the
document growing 102 -> 425 KB, 74% of WAL. These tests drive the real three-call pipeline (bench
provider, evidence and registry doubles) through the real SqlCandidateCheckpoint over an in-memory
job ledger and count, for one whole generation:

- row-locked checkpoint transactions (`with_for_update` on the job row);
- bytes encrypted for checkpoint storage (the job column + entry rows);
- the largest single checkpoint encryption;
and a poll of the finished job (SqlJobRepo.get): nothing stage-shaped is decrypted.
Before: every read/write locked and re-encrypted the whole document (the largest write was the
whole document). After: reads are unlocked, each write encrypts one entry, a poll decrypts no
snapshot or answer.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    CheckpointEvidenceRetriever,
    CheckpointExerciseRepo,
    SqlCandidateCheckpoint,
)
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.plan_generation_job import PlanGenerationJob
from tests.unit.test_candidate_durable_recovery import no_sleep
from tests.fixture_schema import create_tables

JOB, PATIENT, CLINIC, DOCTOR = "db2-job", 41, 11, 7


@pytest.fixture(autouse=True)
def _outside_any_run():
    yield
    call_ledger._CONTEXT.set(None)


@pytest.fixture
def factory(monkeypatch, tmp_path):
    """A job ledger with ONE CONNECTION PER THREAD, transactions serialized.

    The shared jobs/conftest `factory` is an in-memory StaticPool database: every
    session gets the SAME sqlite3 connection. The pipeline runs up to three
    evidence retrievals at once (pipeline/sources.py `_RETRIEVAL_CONCURRENCY`),
    each through its own db_in_thread worker, so their checkpoint transactions
    interleaved on that one connection: measured 1 connection with 1-2
    overlapping cross-thread transactions per run, and 6 of 10 runs of this file
    failed (FlushError on the entry INSERT, ClaimNotCurrentError, sqlite3
    "commit returned NULL"). Production never shares a connection between
    sessions, and every checkpoint write takes the job's row lock
    (SqlCandidateCheckpoint._job, with_for_update). Here each session takes its
    own connection to a file database and BEGIN IMMEDIATE serializes the
    transactions, the SQLite equivalent of that row lock.
    """
    from sqlalchemy import create_engine, event

    from app.db import database
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob

    engine = create_engine(
        f"sqlite:///{tmp_path / 'db2.sqlite'}", connect_args={"check_same_thread": False, "timeout": 60}
    )

    @event.listens_for(engine, "connect")
    def _driver_does_not_begin(dbapi_connection, _record):
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin_immediate(connection):
        connection.exec_driver_sql("BEGIN IMMEDIATE")

    create_tables(
        engine, [PlanGenerationJob.__table__, PlanGenerationCall.__table__, PlanGenerationEvent.__table__]
    )
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)
    yield factory
    engine.dispose()


def _seed(factory):
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id=JOB, doctor_id=DOCTOR, clinic_id=CLINIC, patient_id=PATIENT, request_payload={},
                request_hash="db2-request", status="running", worker_id=get_worker_id(), attempt_count=1,
            )
        )
        db.commit()


class _Counter:
    """Counts on the real code path, without patching the column type:
    - `locks`: row-locked transactions the checkpoint opened (Query.with_for_update
      called from candidate_checkpoint.py);
    - `encrypted`: ciphertext bytes of each checkpoint write (job column or entry
      row), read from the statements' bound parameters;
    - `decrypted`: ciphertext lengths the encryptor decrypted (every column)."""

    def __init__(self, monkeypatch, engine):
        import sys

        from sqlalchemy import event
        from sqlalchemy.orm import Query

        from app.core import encryption

        self.locks = 0
        self.encrypted: list[int] = []
        self.decrypted: list[int] = []
        counter = self
        real_lock = Query.with_for_update

        def with_for_update(query, *a, **k):
            if sys._getframe(1).f_code.co_filename.endswith("candidate_checkpoint.py"):
                counter.locks += 1
            return real_lock(query, *a, **k)

        monkeypatch.setattr(Query, "with_for_update", with_for_update)

        def statements(conn, cursor, statement, parameters, context, executemany):
            upper = statement.upper()
            if not upper.lstrip().startswith(("INSERT", "UPDATE")):
                return
            if "PLAN_GENERATION_CHECKPOINT_ENTRIES" not in upper and "CANDIDATE_CHECKPOINT_JSON" not in upper:
                return
            rows = parameters if executemany else [parameters]
            for row in rows:
                values = row.values() if isinstance(row, dict) else row
                sizes = [len(v) for v in values if isinstance(v, (bytes, bytearray, memoryview))]
                if sizes:
                    counter.encrypted.append(max(sizes))

        event.listen(engine, "before_cursor_execute", statements)
        monkeypatch.setattr(self, "_detach", lambda: event.remove(engine, "before_cursor_execute", statements), raising=False)
        real_get = encryption.get_encryptor

        class _Recording:
            def __init__(self, inner):
                self._inner = inner

            def decrypt(self, ciphertext, *a, **k):
                counter.decrypted.append(len(ciphertext))
                return self._inner.decrypt(ciphertext, *a, **k)

            def __getattr__(self, name):
                return getattr(self._inner, name)

        monkeypatch.setattr(encryption, "get_encryptor", lambda: _Recording(real_get()))


async def _one_generation(factory, monkeypatch):
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_three_stage_pipeline import CASE

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    _seed(factory)
    store = SqlCandidateCheckpoint(
        subject={"job_id": JOB, "patient_id": PATIENT, "clinic_id": CLINIC, "doctor_id": DOCTOR},
        policy_hash="0" * 64,
        worker_id=get_worker_id(),
    )
    call_ledger.begin(JOB, 1)
    pipeline = CandidatePipeline(
        llm=CandidateRecoveryProvider(
            RecordingLLMProvider(SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS))), store, sleep=no_sleep
        ),
        evidence_retriever=CheckpointEvidenceRetriever(BenchEvidence(), store),
        exercise_repo=CheckpointExerciseRepo(BenchExerciseRepo(pool=bench_pool(24)), store),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    counter = _Counter(monkeypatch, factory.kw["bind"])
    outcome = await pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    call_ledger._CONTEXT.set(None)
    return outcome, counter


def _checkpoint_size(factory) -> int:
    """The whole document's ciphertext size, as the old design stored it."""
    from app.core.encryption import EncryptedJSON

    with factory() as db:
        document = db.get(PlanGenerationJob, JOB).candidate_checkpoint_json
    return len(EncryptedJSON().process_bind_param(document, None))


@pytest.mark.asyncio
async def test_a_generation_writes_entries_not_the_whole_document(factory, monkeypatch):
    outcome, counter = await _one_generation(factory, monkeypatch)
    assert outcome.disposition == "PROCEED", outcome.failure
    whole = _checkpoint_size(factory)
    with factory() as db:
        from app.models.plan_generation_checkpoint_entry import PlanGenerationCheckpointEntry

        rows = db.query(PlanGenerationCheckpointEntry).filter_by(job_id=JOB).count()
    assert rows >= 5, "each llm stage, evidence and registry snapshot is its own row"
    # No checkpoint encryption carries the whole document: the largest single
    # write is one entry (the previous design re-encrypted the whole document
    # at every write, ending at its full size).
    assert max(counter.encrypted) < whole / 2, (max(counter.encrypted), whole)
    # Only writes take the job's row lock; reads and reconciliations do not.
    writes = rows  # every entry written once at least
    assert counter.locks <= 2 * writes + 2, counter.locks
    print(f"DB2-COUNTS locks={counter.locks} encryptions={len(counter.encrypted)} "
          f"encrypted_bytes={sum(counter.encrypted)} largest={max(counter.encrypted)} whole={whole} rows={rows}")


@pytest.mark.asyncio
async def test_a_poll_of_the_job_decrypts_no_stage_payload(factory, monkeypatch):
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo

    from app.models.plan_generation_episode import PlanGenerationEpisode

    create_tables(factory.kw["bind"], PlanGenerationEpisode)  # the poll's episode projection
    await _one_generation(factory, monkeypatch)
    whole = _checkpoint_size(factory)
    counter = _Counter(monkeypatch, factory.kw["bind"])
    with factory() as db:
        record = await SqlJobRepo(db).get(job_id=JOB, doctor_id=DOCTOR, clinic_id=CLINIC)
    assert record is not None and record.dispatch_recovery["checkpoint_state"] == "observed"
    # The poll decrypts the job's own encrypted columns and the checkpoint
    # HEADER; never an entry value (no uncertain dispatch here).
    assert sum(counter.decrypted) < whole / 2, (counter.decrypted, whole)
    assert counter.locks == 0


def test_the_document_api_round_trips_through_rows(factory):
    _seed(factory)
    document = {"identity": {"job_id": JOB}, "entries": {"llm:a:1": {"state": "complete"}, "evidence:e": {"articles": []}}}
    with factory() as db:
        row = db.get(PlanGenerationJob, JOB)
        row.candidate_checkpoint_json = document
        db.commit()
    with factory() as db:
        row = db.get(PlanGenerationJob, JOB)
        assert row.candidate_checkpoint_json == document
        assert row._checkpoint_header == {"identity": {"job_id": JOB}, "entries": {}}
        row.candidate_checkpoint_json = {**document, "entries": {"llm:a:1": {"state": "failed"}}}
        db.commit()
    with factory() as db:
        assert db.get(PlanGenerationJob, JOB).candidate_checkpoint_json["entries"] == {"llm:a:1": {"state": "failed"}}


def test_a_document_stored_before_the_rows_is_read_unchanged(factory):
    """A pre-v1155 job keeps its entries in the column; readers merge."""
    _seed(factory)
    legacy = {"identity": {"job_id": JOB}, "entries": {"llm:a:1": {"state": "pending"}}}
    with factory() as db:
        db.get(PlanGenerationJob, JOB)._checkpoint_header = legacy
        db.commit()
    with factory() as db:
        assert db.get(PlanGenerationJob, JOB).candidate_checkpoint_json == legacy
