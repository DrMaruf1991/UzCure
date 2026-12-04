"""The enqueue route authorizes every intent before delegating durable replay."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response

from app.features.plan_generation.api import routes
from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.features.plan_generation.domain.entities import PlanLanguage
from app.features.plan_generation.infrastructure.request_receipts import EnqueuedSubmission


class _CountingDb:
    """A db double that can answer the plan-limit count, and nothing else.

    The enqueue route counts the patient's active plans before capturing a
    chart, so a bare `object()` dies on `.query` and fails this test for a
    reason it does not guard. Same doctrine as the snapshot double below: the
    stub takes the real contract rather than the route bending to the stub.
    """

    def query(self, *_args, **_kwargs):
        return self

    def filter(self, *_args, **_kwargs):
        return self

    def count(self):
        return 0


def test_full_client_identity_precedes_chart_capture_and_authorizes_every_replay(monkeypatch):
    access, captures, hashes, dispatched = [], [], [], []
    # THE DOUBLE TAKES THE REAL SIGNATURE, checked against it. Multi-document
    # intake added `document_ids` to the route's call and this stub still
    # declared only `document_id`, so every enqueue died on an unexpected
    # keyword — a test failing because the double drifted from the contract,
    # which says nothing about the route and hides what the test guards. The
    # assertion below fails loudly and by name the next time the contract moves.
    import inspect

    real_snapshot_params = set(
        inspect.signature(routes.assemble_patient360_snapshot).parameters
    )

    async def snapshot(db, *, patient_id, clinic_id, doctor_id, document_id=None, document_ids=None):
        captures.append(patient_id)
        return {'captured_at': str(len(captures)), 'content_sha256': 'same-facts', 'sources': []}

    assert real_snapshot_params <= set(inspect.signature(snapshot).parameters) | {'db'}, (
        'assemble_patient360_snapshot gained a parameter this double does not accept: '
        f'{real_snapshot_params - set(inspect.signature(snapshot).parameters)}'
    )
    monkeypatch.setattr(routes, 'assemble_patient360_snapshot', snapshot)
    monkeypatch.setattr(routes, '_resolve_output_language', lambda *a: SimpleNamespace(language=PlanLanguage.EN, source='explicit'))
    monkeypatch.setattr(routes, 'assert_patient_access', lambda db, user, pid, cid: access.append((user.id, pid, cid)))
    monkeypatch.setattr(routes, 'schedule_job', lambda jid, body: dispatched.append((jid, body)))
    # The plan-limit slot count is plan_limit_service's own contract (C7-5, tested on PostgreSQL in
    # test_plan_limit_counts_only_plans_in_use); here the patient has slots free.
    monkeypatch.setattr(routes, 'count_active_plans_for_patient', lambda *_a, **_k: 0)
    async def receipt(db, **values):
        assert access, 'authorization must happen before receipt lookup'
        hashes.append(values['client_request_hash'])
        if len(hashes) == 1:
            payload, semantic_hash = await values['prepare_payload']()
            assert semantic_hash == routes._hash_payload(payload)
            return EnqueuedSubmission('job-1', True, payload)
        return EnqueuedSubmission('job-1', False)
    monkeypatch.setattr(routes, 'enqueue_submission', receipt)
    body = GeneratePlanRequestDTO(patient_id=42, case_history_text='  Complete unchanged chronic stroke case: sixty-four year old woman, twelve weeks after left ischaemic stroke, walking with a stick, cleared for outpatient strengthening and balance training.  ', output_language='en')
    async def run(value=body, doctor=1, clinic=1):
        return await routes.enqueue_plan_job(request=None, body=value, response=Response(), idempotency_key='explicit-intent', db=_CountingDb(), current_user=SimpleNamespace(id=doctor, role='doctor'), clinic_id=clinic)
    assert asyncio.run(run()).job_id == asyncio.run(run()).job_id
    assert hashes[0] == hashes[1]
    assert len(captures) == len(dispatched) == 1 and len(access) == 2
    assert dispatched[0][1]['case_history_text'] == body.case_history_text
    asyncio.run(run(body.model_copy(update={'is_pregnant': True})))
    asyncio.run(run(doctor=2))
    assert hashes[2] != hashes[0] and hashes[3] != hashes[0]
    def revoked(*args):
        raise HTTPException(403, 'Assignment revoked')
    monkeypatch.setattr(routes, 'assert_patient_access', revoked)
    with pytest.raises(HTTPException):
        asyncio.run(run())
    assert len(hashes) == 4 and len(dispatched) == 1
