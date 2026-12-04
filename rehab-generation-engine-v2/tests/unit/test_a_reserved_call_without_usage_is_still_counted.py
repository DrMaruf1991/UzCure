"""A request the write-ahead ledger reserved is counted even with no usage row
(ledger V2-A1, A02-F3).

generation_condition read the job's calls from llm_usage_logs. A reservation
whose usage row was never written -- lost to an outage (OM-14), a finalise that
never ran, a pending request -- was invisible to the three-call contract.
"""

from __future__ import annotations

from app.features.plan_generation.application.generation_condition import generation_condition
from app.models.plan_generation_call import PlanGenerationCall
from tests.unit.test_generation_condition_enforces_the_call_contract import (  # noqa: F401
    JOB,
    A,
    V,
    W,
    _calls,
    db,
)


def _reserved_without_usage(db, stage, outcome="completed"):
    # Ids above the usage rows' physical ids (the helper numbers those 1..n).
    next_id = 100 + db.query(PlanGenerationCall).count()
    db.add(
        PlanGenerationCall(id=next_id, job_id=JOB, attempt_no=1, stage=stage, outcome=outcome)
    )
    db.commit()


def test_reservations_with_no_usage_row_count_against_the_contract(db):
    _calls(db, (A, True), (W, True), (V, True))
    for stage in (V, V, V):  # three more requests whose usage rows were lost
        _reserved_without_usage(db, stage)
    condition = generation_condition(db, JOB)
    assert condition["llm"]["physical_calls"] == 6, "reserved requests were invisible"
    assert "call_cap_exceeded:6>3" in condition["violations"]
    assert f"three_call_contract:repeated:{V}=4" in condition["violations"]


def test_a_pending_reservation_is_a_request_that_may_have_been_billed(db):
    _calls(db, (A, True))
    _reserved_without_usage(db, W, outcome="pending")
    assert generation_condition(db, JOB)["llm"]["physical_calls"] == 2


def test_a_locally_refused_reservation_is_no_request(db):
    _calls(db, (A, True))
    _reserved_without_usage(db, W, outcome="context_overflow")
    assert generation_condition(db, JOB)["llm"]["physical_calls"] == 1
