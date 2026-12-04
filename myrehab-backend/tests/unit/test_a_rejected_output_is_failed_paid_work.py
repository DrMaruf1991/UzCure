"""C2 / C10: a completed call whose output the pipeline refused is failed paid work.

The provider billed it and nothing downstream used it. Stored as a success, its
retry read as a hidden second call of the stage instead of the one technical
retry it is (P1-T1's rule: a retry follows a FAILED call of the same stage).
"""

from __future__ import annotations

import asyncio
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


async def test_a_schema_rejected_answer_is_recorded_failed_and_its_retry_is_the_second_row():
    spend_ledger.begin()
    leaf = SpendTrackingLLMProvider(
        _Scripted(_response({"facts": "not a list"}), _response({"facts": ["tail fact"]}))
    )

    async def _no_sleep(_seconds):
        return None

    provider = CandidateRecoveryProvider(leaf, checkpoint=None, sleep=_no_sleep)
    answer = await provider.call_with_tool(replace(_request(), technical_attempt_limit=2))

    assert answer.tool_input == {"facts": ["tail fact"]}
    rows = spend_ledger.totals()["call_entries"]
    assert [(r["generation_stage"], r.get("aborted", False), r.get("outcome")) for r in rows] == [
        ("assess_patient_context", True, "rejected_output"),
        ("assess_patient_context", False, None),
    ]


async def _no_sleep(_seconds):
    return None


async def test_a_failed_rejection_write_never_masks_the_calls_own_failure():
    """The rejection bookkeeping is best-effort. A transient DB error while marking
    the call row (PG slot exhaustion) must not turn a recoverable schema failure
    into an unrecoverable OperationalError that loses the layer's retry."""
    from sqlalchemy.exc import OperationalError

    from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint, SequenceProvider

    class RejectWriteFails(MemoryCheckpoint):
        async def reject_call(self, call_id):
            raise OperationalError("UPDATE plan_generation_calls", {}, Exception("no slots"))

    leaf = SequenceProvider(*(replace(_response({}), physical_call_id=n) for n in (41, 42)))
    store = RejectWriteFails()
    with pytest.raises(ToolCallMissingError):
        await CandidateRecoveryProvider(leaf, store, sleep=_no_sleep).call_with_tool(_request())
    assert len(leaf.requests) == 2, "the schema failure kept its one retry"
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
    database.Base.metadata.create_all(
        engine,
        tables=[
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


async def test_concurrent_verification_batches_mark_the_rejected_batch_not_its_sibling(ledger):
    """Batch B's answer reaches the spend ledger while batch A's call row is
    still being finalised, so "the latest entry of the stage" was B's. The
    rejection must land on A's own row, found by its physical_call_id."""
    b_called, a_returned = asyncio.Event(), asyncio.Event()
    first_row: dict[str, int] = {}

    class Leaf:
        async def call_with_tool(self, req):
            batch = json.loads(req.user_message)["batch"]
            first = batch not in first_row
            first_row.setdefault(batch, spend_ledger._PHYSICAL_CALL_ID.get())
            if batch == "A" and first:
                await b_called.wait()
                a_returned.set()  # B answers while A's call row is finalised
                return _response({"facts": "not a list"})
            if batch == "B":
                b_called.set()
                await a_returned.wait()
            return _response({"facts": ["tail fact"]})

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
    await asyncio.gather(*(provider.call_with_tool(batch) for batch in batches))

    rows = {row["physical_call_id"]: row for row in spend_ledger.totals()["call_entries"]}
    assert rows[first_row["A"]].get("outcome") == "rejected_output"
    assert "aborted" not in rows[first_row["B"]]
    assert sum(bool(row.get("aborted")) for row in rows.values()) == 1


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
    answer = await provider.call_with_tool(_request())
    assert answer.tool_input == {"facts": ["tail fact"]}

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
        assert [(row.success, row.outcome) for row in rows] == [
            (False, "rejected_output"),
            (True, "completed"),
        ]
