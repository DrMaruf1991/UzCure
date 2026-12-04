"""C2 / C10: a completed call whose output the pipeline refused is failed paid work.

The provider billed it and nothing downstream used it. Stored as a success, it
read as a clean call. Under the three-call contract (owner, 2026-10-09) it is
also the stage's one call: nothing re-buys it, so the refusal is the layer's
typed failure and the ledgers say the spend bought nothing.
"""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.ports import LLMRequest, LLMResponse
from app.features.plan_generation.application.spend_ledger import SpendTrackingLLMProvider
from app.features.plan_generation.domain.errors import ToolCallMissingError
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from tests.fixture_schema import create_tables

SCHEMA = {
    "type": "object",
    "required": ["facts"],
    "properties": {"facts": {"type": "array", "items": {"type": "string"}}},
    "additionalProperties": False,
}


def _request():
    return LLMRequest(
        system=[{"text": "preserve every fact"}],
        user_message=json.dumps({"case": "tail fact"}),
        tool_schema=SCHEMA,
        tool_name="assess",
        generation_stage="assess_patient_context",
        routing_tier="economy",
        max_output_tokens=4096,
        deadline_s=120,
    )


def _response(tool_input):
    return LLMResponse(
        tool_input=tool_input,
        raw_text="",
        input_tokens=100,
        output_tokens=50,
        cache_read_tokens=0,
        cache_creation_tokens=0,
        latency_ms=10,
        model="approved-test-model",
        estimated_cost_usd=0.01,
    )


class _Scripted:
    def __init__(self, *answers):
        self._answers = list(answers)

    async def call_with_tool(self, request):
        return self._answers.pop(0)


def test_mark_rejected_turns_the_latest_live_call_of_that_stage_into_failed_paid_work():
    spend_ledger.begin()
    for stage in ("assess_patient_context", "author_grounded_rehabilitation_plan"):
        spend_ledger.record(
            SimpleNamespace(model="m", estimated_cost_usd=0.01), generation_stage=stage
        )
    spend_ledger.mark_rejected(stage="assess_patient_context")
    first, second = spend_ledger.totals()["call_entries"]
    assert (first["aborted"], first["outcome"], first["estimated_cost_usd"]) == (
        True,
        "rejected_output",
        0.01,
    )
    assert "aborted" not in second


def test_without_an_id_the_latest_live_entry_of_the_stage_is_marked_and_a_marked_one_skipped():
    spend_ledger.begin()
    for stage in (
        "assess_patient_context",
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "assess_patient_context",
    ):
        spend_ledger.record(
            SimpleNamespace(model="m", estimated_cost_usd=0.01), generation_stage=stage
        )
    spend_ledger.mark_rejected(stage="assess_patient_context")  # the latest of its stage
    spend_ledger.mark_rejected(stage="assess_patient_context")  # skips it, takes the 2nd
    rows = spend_ledger.totals()["call_entries"]
    assert [r.get("outcome") for r in rows] == [None, "rejected_output", None, "rejected_output"]


async def test_a_schema_rejected_answer_is_recorded_failed_and_nothing_replaces_it():
    """Was: ... and its retry is the second row. Even a request that asks for two
    attempts gets one: the refused answer is failed paid work, the only row."""
    spend_ledger.begin()
    scripted = _Scripted(_response({"facts": "not a list"}), _response({"facts": ["tail fact"]}))
    leaf = SpendTrackingLLMProvider(scripted)

    async def _no_sleep(_seconds):
        return None

    provider = CandidateRecoveryProvider(leaf, checkpoint=None, sleep=_no_sleep)
    with pytest.raises(ToolCallMissingError):
        await provider.call_with_tool(replace(_request(), technical_attempt_limit=2))

    rows = spend_ledger.totals()["call_entries"]
    assert [(r["generation_stage"], r.get("aborted", False), r.get("outcome")) for r in rows] == [
        ("assess_patient_context", True, "rejected_output"),
    ]
    assert len(scripted._answers) == 1, "the valid answer was never bought"


async def _no_sleep(_seconds):
    return None


async def test_a_failed_rejection_write_never_masks_the_calls_own_failure():
    """The rejection bookkeeping is best-effort. A transient DB error while marking
    the call row (PG slot exhaustion) must not replace the layer's own typed
    failure (a schema-invalid answer) with an OperationalError."""
    from sqlalchemy.exc import OperationalError

    from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint, SequenceProvider

    class RejectWriteFails(MemoryCheckpoint):
        async def reject_call(self, call_id):
            raise OperationalError("UPDATE plan_generation_calls", {}, Exception("no slots"))

    leaf = SequenceProvider(*(replace(_response({}), physical_call_id=n) for n in (41, 42)))
    store = RejectWriteFails()
    with pytest.raises(ToolCallMissingError):
        await CandidateRecoveryProvider(leaf, store, sleep=_no_sleep).call_with_tool(_request())
    assert len(leaf.requests) == 1, "the refused answer was the stage's one call"
    failed = [entry for key, entry in store.entries.items() if key.startswith("llm:")]
    assert [entry["error_type"] for entry in failed] == ["ToolCallMissingError"]


def test_mark_rejected_by_physical_call_id_marks_that_row_not_the_latest():
    spend_ledger.begin()
    for identity in (7, 8):
        token = spend_ledger._PHYSICAL_CALL_ID.set(identity)
        try:
            spend_ledger.record(_response({}), generation_stage="verify_complete_artifact")
        finally:
            spend_ledger._PHYSICAL_CALL_ID.reset(token)
    spend_ledger.mark_rejected(stage="verify_complete_artifact", physical_call_id=7)
    rows = spend_ledger.totals()["call_entries"]
    assert [(r["physical_call_id"], r.get("outcome")) for r in rows] == [
        (7, "rejected_output"),
        (8, None),
    ]


JOB = {"job_id": "job-rejected", "patient_id": 1, "clinic_id": 2, "doctor_id": 3}


@pytest.fixture
def ledger(monkeypatch, tmp_path):
    """The real call ledger, checkpoint and usage tables on SQLite. No vendor.

    A file, not StaticPool's one shared connection: concurrent batches write
    their call rows from two executor threads at once.
    """
    from app.db import database
    from app.models.llm_usage_log import LLMUsageLog
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob

    engine = create_engine(
        f"sqlite:///{tmp_path / 'ledger.db'}", connect_args={"check_same_thread": False}
    )
    # Events too: reconciliation reads the job's episode floor (C5 retries).
    create_tables(
        engine,
        [
            PlanGenerationJob.__table__,
            PlanGenerationCall.__table__,
            LLMUsageLog.__table__,
            PlanGenerationEvent.__table__,
        ],
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(
        "app.features.plan_generation.jobs.identity.get_worker_id", lambda: "worker"
    )
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id=JOB["job_id"],
                patient_id=JOB["patient_id"],
                clinic_id=JOB["clinic_id"],
                doctor_id=JOB["doctor_id"],
                request_payload={"case": "tail fact"},
                request_hash="request",
                status="running",
                worker_id="worker",
                attempt_count=1,
            )
        )
        db.commit()
    calls = spend_ledger._CALLS.set([])
    context = call_ledger._CONTEXT.set(None)
    call_ledger.begin(JOB["job_id"], 1)
    try:
        yield factory
    finally:
        call_ledger._CONTEXT.reset(context)
        spend_ledger._CALLS.reset(calls)
        engine.dispose()


async def test_a_second_request_of_the_stage_is_refused_and_only_the_sent_one_is_rejected(ledger):
    """Was: concurrent verification batches mark the rejected batch, not its
    sibling. VERIFY is one request now: after its refused answer a second request
    of the stage is refused by the recorder before the wire (no spend entry,
    nothing to mark), and the one sent is the only failed paid work, marked on
    its own row by its physical_call_id. (Concurrent requests of one stage are
    serialised by the job row lock on PostgreSQL:
    test_concurrent_presentation_reservations_hold_their_caps.)"""
    from app.features.plan_generation.application.dispatch_budget import PhysicalCallCapReached

    sent: list[int] = []

    class Leaf:
        async def call_with_tool(self, req):
            sent.append(spend_ledger._PHYSICAL_CALL_ID.get())
            return _response({"facts": "not a list"})

    provider = CandidateRecoveryProvider(
        RecordingLLMProvider(SpendTrackingLLMProvider(Leaf())), sleep=_no_sleep
    )
    batches = [
        replace(
            _request(),
            generation_stage="verify_complete_artifact",
            user_message=json.dumps({"batch": batch}),
        )
        for batch in ("A", "B")
    ]
    with pytest.raises(ToolCallMissingError):
        await provider.call_with_tool(batches[0])
    with pytest.raises(PhysicalCallCapReached):
        await provider.call_with_tool(batches[1])

    assert len(sent) == 1
    rows = spend_ledger.totals()["call_entries"]
    assert [(row["physical_call_id"], row.get("outcome")) for row in rows] == [(sent[0], "rejected_output")]


async def test_a_rejected_answer_stays_failed_through_the_canonical_usage_replay(ledger):
    """worker.py writes the spend ledger's usage rows, then replays every call of
    the job from the call ledger over them (reconcile_canonical_job_usage). The
    replay read the refused answer's call row as "completed" and rewrote the
    usage row success=True, so the rejection must be in the call ledger too."""
    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        SqlCandidateCheckpoint,
    )
    from app.features.plan_generation.infrastructure.usage_reconciliation import (
        reconcile_canonical_job_usage,
    )
    from app.features.plan_generation.jobs.worker import _record_generation_usage
    from app.models.llm_usage_log import LLMUsageLog

    leaf = _Scripted(_response({"facts": "not a list"}), _response({"facts": ["tail fact"]}))
    checkpoint = SqlCandidateCheckpoint(subject=JOB, policy_hash="policy", worker_id="worker")
    provider = CandidateRecoveryProvider(
        RecordingLLMProvider(SpendTrackingLLMProvider(leaf)), checkpoint, sleep=_no_sleep
    )
    with pytest.raises(ToolCallMissingError):
        await provider.call_with_tool(_request())

    with ledger() as db:
        _record_generation_usage(
            db,
            JOB["doctor_id"],
            JOB["patient_id"],
            JOB["clinic_id"],
            spend_ledger.totals(),
            success=True,
        )
        reconcile_canonical_job_usage(db, job_id=JOB["job_id"])
        rows = db.query(LLMUsageLog).order_by(LLMUsageLog.physical_call_id).all()
        assert [(row.success, row.outcome) for row in rows] == [(False, "rejected_output")]
