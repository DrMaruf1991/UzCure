"""A paid call's reservation whose COMMIT acknowledgement is lost is reused, never written twice (HX R1-08).

The old engine's call_recorder wrote the pending reservation, the database committed it, and the
connection dropped before the acknowledgement reached the caller; the retried insert wrote a SECOND
reservation for one dispatch (call_recorder.py:226). Its fix (v1148 reservation_token, before the v2
baseline): every reservation carries a token chosen before the first write, and a retry that finds its
own token reuses that row. The PostgreSQL regression
(tests/features/plan_generation/infrastructure/test_paid_reservation_durability.py) skips without a
dedicated database; this is the same fault on the file-backed SQLite job ledger every test run has.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.db import database
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.test_one_attempt_clock_bounds_every_stage import worker_db
from tests.unit.test_candidate_durable_recovery import request, response


class _Leaf:
    def __init__(self):
        self.calls = 0

    async def call_with_tool(self, req):
        self.calls += 1
        return response()


@pytest.mark.parametrize("cap", [1, 6])
def test_a_lost_commit_ack_reuses_the_reservation(monkeypatch, tmp_path, cap):
    db = worker_db(monkeypatch, tmp_path)
    job = f"ack-loss-{cap}"
    with db.factory() as s:
        s.add(PlanGenerationJob(id=job, doctor_id=7, clinic_id=1, patient_id=None, request_payload={},
                                request_hash=job, status="running", worker_id=get_worker_id(),
                                attempt_count=1, started_at=datetime.now(timezone.utc)))
        s.commit()
    call_ledger.begin(job, 1, physical_call_cap=cap)
    armed = [True]

    class AckLostSession(Session):
        def commit(self):
            trigger = armed[0] and any(isinstance(row, PlanGenerationCall) for row in self.new)
            super().commit()
            if trigger:
                armed[0] = False
                raise OperationalError(None, None, Exception("injected committed acknowledgement loss"),
                                       connection_invalidated=True)

    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=db.engine, class_=AckLostSession))
    leaf = _Leaf()
    try:
        asyncio.run(RecordingLLMProvider(leaf).call_with_tool(request()))
    finally:
        call_ledger._CONTEXT.set(None)
    assert armed == [False], "the acknowledgement loss was never injected"
    with db.factory() as s:
        rows = s.query(PlanGenerationCall).filter_by(job_id=job).all()
    assert leaf.calls == 1
    assert len(rows) == 1, "one dispatch acquired two reservations after a lost commit acknowledgement"
    assert rows[0].outcome == "completed"
