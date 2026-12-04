"""A worker run against a real job table: SQLite, the real SqlJobRepo, the real
write-ahead call ledger (RecordingLLMProvider) and recorded provider answers.

Only the three-call pipeline itself is replaced, by a scripted coroutine that
reports progress and issues calls through the provider chain the worker built,
so every fence, heartbeat, terminal write and usage replay on the path is the
production code. No provider is ever contacted: the leaf below the recording
boundary returns recorded answers.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, Awaitable, Callable

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.application.ports import LLMRequest, LLMResponse
from tests.fixture_schema import create_tables

PAYLOAD = {
    "doctor_id": 1,
    "clinic_id": 1,
    "case_history_text": "x " * 40,
    "output_language": "en",
}


def request(stage: str = "author_grounded_rehabilitation_plan", text: str = "case") -> LLMRequest:
    return LLMRequest(
        system=[{"type": "text", "text": "system"}],
        user_message=text,
        tool_name="emit",
        tool_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
        max_output_tokens=1024,
        thinking_effort="low",
        generation_stage=stage,
        deadline_s=60.0,
    )


class RecordedLeaf:
    """The vendor leaf: answers from a recording, counts every dispatch."""

    def __init__(self, *, hold: asyncio.Event | None = None):
        self.dispatched: list[str] = []
        self.hold = hold
        self.started = asyncio.Event()

    async def call_with_tool(self, req: LLMRequest) -> LLMResponse:
        self.dispatched.append(str(req.generation_stage))
        self.started.set()
        if self.hold is not None:
            await self.hold.wait()
        return LLMResponse(
            tool_input={"ok": True},
            raw_text="",
            input_tokens=100,
            output_tokens=50,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            latency_ms=5,
            model="recorded",
            estimated_cost_usd=0.01,
        )


@pytest.fixture
def real_db(monkeypatch, tmp_path):
    """A file-backed SQLite job ledger that every session in the run shares."""
    import app.models  # noqa: F401 - registers every table on Base.metadata
    from app.core import db_retry
    from app.db import database
    from app.features.plan_generation.jobs import worker
    from app.models.ai_audit_log import AIAuditLog
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import AiSuggestedExercise, PlanGenerationJob

    engine = create_engine(
        f"sqlite:///{tmp_path / 'jobs.db'}", connect_args={"check_same_thread": False}
    )
    tables = [
        PlanGenerationJob.__table__,
        PlanGenerationCall.__table__,
        PlanGenerationEvent.__table__,
        AiSuggestedExercise.__table__,
        AIAuditLog.__table__,
    ]
    try:
        from app.models.llm_usage_log import LLMUsageLog

        tables.append(LLMUsageLog.__table__)
    except Exception:  # pragma: no cover
        pass
    create_tables(engine, tables)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(db_retry, "_OUTAGE_DELAYS_S", (0, 0))
    # This ledger has no patient tables. The record-name read stops a run that
    # cannot complete it (SILENT-5); it is pinned by
    # test_no_dispatch_without_the_patients_known_names and
    # tests/unit/test_record_known_people_are_deidentified.py.
    monkeypatch.setattr(worker, "_patient_known_identifiers", lambda db, patient_id, clinic_id: ())
    from app.services import generation_notifications

    monkeypatch.setattr(generation_notifications, "queue_completion_notices", lambda *a, **k: True)
    yield SimpleNamespace(engine=engine, factory=factory)
    engine.dispose()


def seed_job(factory, job_id: str, *, status: str = "queued", **kw) -> None:
    from datetime import datetime, timezone

    from app.models.plan_generation_job import PlanGenerationJob

    with factory() as s:
        s.add(
            PlanGenerationJob(
                id=job_id,
                doctor_id=PAYLOAD["doctor_id"],
                clinic_id=PAYLOAD["clinic_id"],
                status=status,
                progress_step=status,
                request_payload=dict(PAYLOAD),
                request_hash=kw.pop("request_hash", job_id),
                created_at=datetime.now(timezone.utc),
                **kw,
            )
        )
        s.commit()


def job_row(factory, job_id: str):
    from app.models.plan_generation_job import PlanGenerationJob

    with factory() as s:
        return s.get(PlanGenerationJob, job_id)


def call_rows(factory, job_id: str):
    from app.models.plan_generation_call import PlanGenerationCall

    with factory() as s:
        return (
            s.query(PlanGenerationCall)
            .filter(PlanGenerationCall.job_id == job_id)
            .order_by(PlanGenerationCall.id)
            .all()
        )


def patch_pipeline(
    monkeypatch,
    leaf: RecordedLeaf,
    script: Callable[..., Awaitable[Any]],
) -> None:
    """Run `script(llm=..., report=...)` as the pipeline, over the real leaf chain."""
    from app.features.plan_generation.application import candidate_runner
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from app.features.plan_generation.jobs import worker

    monkeypatch.setattr(worker, "build_llm_provider", lambda: RecordingLLMProvider(leaf))
    monkeypatch.setattr(
        worker, "_candidate_policy", lambda: SimpleNamespace(policy_hash=lambda: "0" * 64)
    )

    async def _pipeline(**kw):
        return await script(llm=kw["llm"], report=kw["report_progress"])

    monkeypatch.setattr(candidate_runner, "run_candidate_generation", _pipeline)


def good_outcome():
    from tests.features.plan_generation.jobs.test_displaced_worker_abandons_run import _good_outcome

    return _good_outcome()
