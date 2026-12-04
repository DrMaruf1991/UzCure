"""Legacy approval must not leave a committed plan and a transient job."""
from __future__ import annotations

import os

import pytest
from tests.features.plan_generation.api.current_plan_fixture import review_fields
from sqlalchemy import text

from tests.features.plan_generation.api.test_approval import (
    _disable_rate_limit, _seed_fk_targets, client, db_session,
)
from tests.features.plan_generation.api.test_atomic_activation import (
    _assert_unwritten, _finding_answers, _job_with_findings,
)
from app.features.plan_generation.domain import JobNotApprovable
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_job import PlanGenerationJob

pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    'sqlite' in os.environ.get('DATABASE_URL', 'sqlite:///'), reason='Requires dedicated PostgreSQL',
)]


@pytest.mark.parametrize('stage', ['update_result', 'mark_approved'])
def test_legacy_post_writer_failure_rolls_back_and_retry_creates_one_plan(client, db_session, monkeypatch, stage):
    job_id = _job_with_findings(db_session)
    body = {'expected_edit_count': 0, 'finding_dispositions': _finding_answers(client, job_id)}
    url = f'/api/plans/jobs/{job_id}/approve'
    headers = {'Idempotency-Key': f'legacy-recovery-{job_id}'}
    witnessed_written_plan = []

    async def fail_after_writer(self, **kwargs):
        count = self._db.execute(text('SELECT count(*) FROM rehab_plans')).scalar()
        witnessed_written_plan.append(count)
        assert count == 1, 'Fault injection must occur after the real writer'
        raise JobNotApprovable(f'Injected {stage} failure after writer')

    with monkeypatch.context() as patch:
        patch.setattr(SqlJobRepo, stage, fail_after_writer)
        failed = client.post(url, json={**review_fields(client, job_id), **body}, headers=headers)
    assert failed.status_code == 409, failed.text
    assert witnessed_written_plan == [1]
    _assert_unwritten(db_session, job_id)

    retry = client.post(url, json={**review_fields(client, job_id), **body}, headers=headers)
    assert retry.status_code == 201, retry.text
    repeated = client.post(url, json={**review_fields(client, job_id), **body}, headers=headers)
    assert repeated.status_code == 201 and repeated.json() == retry.json()
    db_session.expire_all()
    job = db_session.get(PlanGenerationJob, job_id)
    assert job.status == 'approved' and job.plan_id == retry.json()['plan_id']
    assert job.edit_count == 0  # Recording the review is not a clinical edit.
    assert db_session.execute(text('SELECT count(*) FROM rehab_plans')).scalar() == 1
    assert db_session.execute(text('SELECT count(*) FROM daily_tasks')).scalar() == 0


def test_legacy_idempotency_key_cannot_replay_a_different_approval_decision(client, db_session):
    job_id = _job_with_findings(db_session)
    body = {'expected_edit_count': 0, 'finding_dispositions': _finding_answers(client, job_id)}
    url = f'/api/plans/jobs/{job_id}/approve'
    headers = {'Idempotency-Key': f'legacy-payload-{job_id}'}
    assert client.post(url, json={**review_fields(client, job_id), **body}, headers=headers).status_code == 201
    changed = client.post(url, json={**review_fields(client, job_id), **{**body, 'note': 'Different clinical review record'}}, headers=headers)
    assert changed.status_code == 409, changed.text
    assert db_session.execute(text('SELECT count(*) FROM rehab_plans')).scalar() == 1


def test_two_concurrent_approvals_with_one_key_both_answer_the_first_receipt(client, db_session):
    """The web client retries with a stable key while the first request is still
    running (doctor-plan-review-gate.tsx:462-476). The request that loses the
    job row answers the winner's receipt, not 409 (P2-T9 review, Important 1)."""
    from concurrent.futures import ThreadPoolExecutor
    import threading

    job_id = _job_with_findings(db_session)
    body = {'expected_edit_count': 0, 'finding_dispositions': _finding_answers(client, job_id)}
    url = f'/api/plans/jobs/{job_id}/approve'
    headers = {'Idempotency-Key': f'legacy-concurrent-{job_id}'}
    barrier = threading.Barrier(2)

    def approve(_):
        barrier.wait(timeout=10)
        return client.post(url, json={**review_fields(client, job_id), **body}, headers=headers)

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(approve, range(2)))
    assert [reply.status_code for reply in replies] == [201, 201], [reply.text for reply in replies]
    assert replies[0].json() == replies[1].json()
    assert db_session.execute(text('SELECT count(*) FROM rehab_plans')).scalar() == 1
    assert db_session.execute(text(
        "SELECT count(*) FROM plan_generation_events WHERE event_type = 'approve_receipt'"
    )).scalar() == 1
