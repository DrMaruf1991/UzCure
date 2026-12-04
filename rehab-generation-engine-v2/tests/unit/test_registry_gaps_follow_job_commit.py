"""Registry review records and a job's terminal result form one fenced write."""
import asyncio
import uuid
from concurrent.futures import ThreadPoolExecutor
import threading

import pytest
from sqlalchemy import event

from app.db.database import SessionLocal, engine
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_job import AiSuggestedExercise, PlanGenerationJob
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.clinic import Clinic
from app.models.user import User
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    create_tables(engine, [PlanGenerationJob.__table__,
        PlanGenerationEvent.__table__, AiSuggestedExercise.__table__, Clinic.__table__, User.__table__])
    session = SessionLocal()
    for clinic_id in (1, 2, 3):
        if session.get(Clinic, clinic_id) is None:
            session.add(Clinic(id=clinic_id, name=f'Registry test {clinic_id}', slug=f'registry-test-{clinic_id}'))
    for doctor_id in (1, 2, 7):
        if session.get(User, doctor_id) is None:
            session.add(User(id=doctor_id, role='doctor', is_active=True, hashed_password='not-a-login-credential'))
    session.commit()
    yield session
    session.rollback()
    session.query(AiSuggestedExercise).delete()
    session.query(PlanGenerationEvent).delete()
    session.query(PlanGenerationJob).delete()
    session.commit()
    session.close()


def job(db, doctor=1, clinic=1):
    row = PlanGenerationJob(id=uuid.uuid4().hex, doctor_id=doctor, clinic_id=clinic,
        status='running', worker_id='owner', progress_step='verifying', request_hash='test', request_payload={})
    db.add(row)
    db.commit()
    return row


def result():
    return {'__meta': {'safety': {'pipeline': 'three-layer',
        'model_authored_exercises': ['Movement A', 'Movement B', 'Movement A'],
        'registry_targeting': {'condition_keywords': ['condition']},
        'subject': {'doctor_id': 999, 'clinic_id': 999}}}}


def finish(db, row, worker='owner'):
    return asyncio.run(SqlJobRepo(db).mark_succeeded(job_id=row.id, worker_id=worker, result=result()))


def test_result_and_unique_gaps_commit_with_authoritative_job_tenant(db):
    row = job(db, doctor=7, clinic=3)
    assert finish(db, row)
    gaps = db.query(AiSuggestedExercise).filter_by(plan_job_id=row.id).all()
    assert {gap.name for gap in gaps} == {'Movement A', 'Movement B'}
    assert all(gap.clinic_id == 3 and gap.doctor_id == 7 for gap in gaps)
    assert all(gap.status == 'pending_review' for gap in gaps)
    assert not finish(db, row)
    assert db.query(AiSuggestedExercise).filter_by(plan_job_id=row.id).count() == 2


def test_displaced_worker_cannot_persist_registry_side_effects(db):
    row = job(db)
    assert not finish(db, row, worker='zombie')
    assert db.query(AiSuggestedExercise).filter_by(plan_job_id=row.id).count() == 0
    db.expire_all()
    assert db.get(PlanGenerationJob, row.id).status == 'running'


def test_registry_failure_cannot_commit_a_false_success_and_session_recovers(db):
    row = job(db)
    def fail_insert(*args):
        raise RuntimeError('injected registry persistence failure')
    event.listen(AiSuggestedExercise, 'before_insert', fail_insert)
    try:
        with pytest.raises(RuntimeError, match='injected registry'):
            finish(db, row)
    finally:
        event.remove(AiSuggestedExercise, 'before_insert', fail_insert)
    assert db.is_active, 'Persistence boundary must roll back its failed transaction'
    db.expire_all()
    assert db.get(PlanGenerationJob, row.id).status == 'running'
    assert finish(db, row)
    assert db.query(AiSuggestedExercise).filter_by(plan_job_id=row.id).count() == 2


def test_same_names_in_different_jobs_do_not_merge_across_tenants(db):
    first = job(db, doctor=1, clinic=1)
    second = job(db, doctor=2, clinic=2)
    assert finish(db, first)
    assert finish(db, second)
    assert db.query(AiSuggestedExercise).filter_by(plan_job_id=first.id, clinic_id=1).count() == 2
    assert db.query(AiSuggestedExercise).filter_by(plan_job_id=second.id, clinic_id=2).count() == 2


@pytest.mark.skipif(engine.dialect.name != 'postgresql', reason='Real concurrent row locking requires PostgreSQL')
def test_simultaneous_terminal_writes_have_one_winner_and_one_gap_set(db):
    row = job(db)
    job_id = row.id
    barrier = threading.Barrier(2)

    def complete():
        with SessionLocal() as session:
            barrier.wait(timeout=10)
            return asyncio.run(SqlJobRepo(session).mark_succeeded(
                job_id=job_id, worker_id='owner', result=result()))

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(complete) for _ in range(2)]
        assert sorted(f.result(timeout=20) for f in futures) == [False, True]
    db.expire_all()
    assert db.get(PlanGenerationJob, job_id).status == 'succeeded'
    assert db.query(AiSuggestedExercise).filter_by(plan_job_id=job_id).count() == 2


@pytest.mark.skipif(engine.dialect.name != 'postgresql', reason='Real concurrent transactions require PostgreSQL')
def test_simultaneous_distinct_clinics_keep_gap_ownership(db):
    rows = [job(db, doctor=1, clinic=1), job(db, doctor=2, clinic=2)]
    scoped_ids = [(row.id, row.doctor_id, row.clinic_id) for row in rows]
    barrier = threading.Barrier(2)

    def complete(job_id):
        with SessionLocal() as session:
            barrier.wait(timeout=10)
            return asyncio.run(SqlJobRepo(session).mark_succeeded(
                job_id=job_id, worker_id='owner', result=result()))

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(complete, job_id) for job_id, _, _ in scoped_ids]
        assert all(f.result(timeout=20) for f in futures)
    db.expire_all()
    for job_id, doctor_id, clinic_id in scoped_ids:
        gaps = db.query(AiSuggestedExercise).filter_by(plan_job_id=job_id).all()
        assert len(gaps) == 2
        assert all(g.clinic_id == clinic_id and g.doctor_id == doctor_id for g in gaps)


@pytest.mark.parametrize('terminal', ['held', 'failed'])
def test_non_success_terminal_states_preserve_gaps_without_approving_them(db, terminal):
    row = job(db)
    repository = SqlJobRepo(db)
    safety = result()['__meta']['safety']
    if terminal == 'held':
        asyncio.run(repository.mark_needs_clinician_input(job_id=row.id, worker_id='owner', assessment=safety))
    else:
        asyncio.run(repository.mark_failed(job_id=row.id, worker_id='owner', code='TEST_FAILURE',
                    message='Injected failure', failure_trace=safety))
    assert db.query(AiSuggestedExercise).filter_by(plan_job_id=row.id, status='pending_review').count() == 2
