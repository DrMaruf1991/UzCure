"""Presentations present only the final clinical master; a refresh request whose outcome is unknown is never re-sent.

Restated for the three-call contract (owner, 2026-10-09). A generation makes no
presentation request: the four presentations are derived, after the master is
final and signed, from AUTHOR's four-language texts and VERIFY's verdict. A
doctor-edit refresh is one translation request and one check
(presentation_propagation); its restart guard is the refresh job's replay gate
(infrastructure/presentation_refresh.replay_refresh_call): a completed request
replays without a dispatch, and a request that was sent and never completed
(cancelled, or left pending by a worker that died) blocks any re-send.

Every wait in this file is bounded (asyncio.wait_for): the retired version of the
cancellation test awaited an event its refresh never set and hung the suite for
600 s (fb88860 discovery run, gate terminal test_timed_out).
"""
import asyncio
from dataclasses import replace
from types import SimpleNamespace
import time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.call_ledger import _classify_exception, prompt_sha
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.presentation_propagation import PropagationRefused, propagate
from app.features.plan_generation.infrastructure import presentation_refresh as repo
from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.models.plan_generation_call import PlanGenerationCall
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.fixture_schema import create_tables
from tests.unit.refresh_double import RefreshDouble
from tests.unit.test_candidate_final_plan_contract import CASE

BOUND = 10.0  # seconds; no wait in this file may exceed it


@pytest.mark.asyncio
async def test_the_presentations_present_exactly_the_final_signed_master(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    finalized, seen = [], []

    class Provider(SchemaDrivenProvider):
        async def call_with_tool(self, req):
            seen.append(req.generation_stage)
            return await super().call_with_tool(req)

    class Pipeline(CandidatePipeline):
        async def _sign_artifact(self, run):
            result = await super()._sign_artifact(run)
            if result.artifact:
                finalized.append(p.make_master(result.artifact["plan"], run.candidates)["revision"])
            return result

    bench = BenchExerciseRepo()
    bench.pool = [replace(row, registry_content_sha256="a" * 64) for row in bench.pool]
    pipe = Pipeline(llm=Provider(hooks=candidate_hooks.HOOKS), evidence_retriever=BenchEvidence(),
                    exercise_repo=bench, policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    outcome = await asyncio.wait_for(
        pipe.run(case_text=CASE, target_language="ru", source_ids=["case_history"],
                 presentation_contract_version=p.MASTER_CONTRACT), timeout=120)
    # Three calls, none of them a presentation request.
    assert seen == ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
    master = outcome.artifact["clinical_master"]
    views = outcome.artifact["plan_presentations"]
    assert finalized and master["revision"] == finalized[-1] == views["master_revision"]
    row = views["presentations"]["ru"]
    assert row["state"] == "READY", row["reason"]
    assert row["master_revision"] == master["revision"]
    body = p.materialize_presentation(master, row, expected_language="ru")
    from app.features.plan_generation.application.pipeline.plan_body import validate_plan_body
    assert any("media the author may not choose" in problem for problem in validate_plan_body(body, doctor_completable=True))
    assert p.valid_final_presentation_body(body)
    body["phases"][0]["exercises"][0]["sets"] = "not-a-number"
    assert not p.valid_final_presentation_body(body)


# ── the refresh's restart guard ──────────────────────────────────────────────


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "refresh.db"), connect_args={"check_same_thread": False})
    create_tables(engine, PlanGenerationCall)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(repo, "refresh_claim_is_current", lambda db, ctx, **kw: True)
    yield sessions
    engine.dispose()


class Worker:
    """One refresh attempt: the job's call path (replay gate, then the provider),
    with each sent request recorded the way the recording leaf records it -
    `pending` before the wire, then its classified outcome."""

    def __init__(self, sessions, attempt_no, provider):
        self.sessions, self.provider = sessions, provider
        self.ctx = {"job_id": "refresh-job", "refresh_id": "r" * 32, "attempt_no": attempt_no}

    async def call(self, request):
        with self.sessions() as db:
            replayed = repo.replay_refresh_call(db, self.ctx, request)
        if replayed is not None:
            return replayed
        with self.sessions() as db:
            row = PlanGenerationCall(job_id=self.ctx["job_id"], refresh_id=self.ctx["refresh_id"],
                                     attempt_no=self.ctx["attempt_no"], stage=request.generation_stage,
                                     call_index=0, outcome="pending", prompt_sha=prompt_sha(request),
                                     reservation_token=f"{self.ctx['attempt_no']}{request.generation_stage}"[:32])
            db.add(row)
            db.commit()
            row_id = row.id
        try:
            response = await self.provider(request)
        except BaseException as exc:
            self._finish(row_id, outcome=_classify_exception(exc))
            raise
        self._finish(row_id, outcome="completed", response_json=response.tool_input)
        return response

    def _finish(self, row_id, **values):
        with self.sessions() as db:
            row = db.get(PlanGenerationCall, row_id)
            for key, value in values.items():
                setattr(row, key, value)
            db.commit()

    async def refresh(self, master):
        return await asyncio.wait_for(propagate(
            master=master, requested="ru", reuse={}, call=self.call,
            record=lambda stage, items, response: SimpleNamespace(operation=stage),
            outcome=SimpleNamespace(calls=[]), deadline=time.monotonic() + 200.0), timeout=BOUND)


def _outcomes(sessions):
    with sessions() as db:
        return sorted((row.attempt_no, row.stage, row.outcome) for row in db.query(PlanGenerationCall))


def _answering(sent):
    double = RefreshDouble()

    async def provider(request):
        sent.append(request.generation_stage)
        return await double(request)
    return provider


MASTER = p.make_master({"reassessment": ["Keep left support for 2 days."]})


@pytest.mark.asyncio
async def test_a_restart_replays_both_completed_refresh_requests_without_a_new_dispatch(ledger):
    sent = []
    for attempt in (1, 2):
        views, _, _ = await Worker(ledger, attempt, _answering(sent)).refresh(MASTER)
        assert views["presentations"]["ru"]["state"] == "READY"
        assert views["master_revision"] == MASTER["revision"]
    assert sent == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    assert _outcomes(ledger) == [(1, p.TRANSLATE_STAGE, "completed"), (1, p.VERIFY_STAGE, "completed")]


@pytest.mark.asyncio
async def test_a_cancelled_sent_translation_stays_unknown_and_a_restart_never_redispatches_it(ledger):
    sent, on_wire, closed = [], asyncio.Event(), asyncio.Event()

    async def hanging(request):
        sent.append(request.generation_stage)
        on_wire.set()
        try:
            await asyncio.Event().wait()  # the vendor never answers
        finally:
            closed.set()

    task = asyncio.create_task(Worker(ledger, 1, hanging).refresh(MASTER))
    await asyncio.wait_for(on_wire.wait(), timeout=BOUND)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=BOUND)
    await asyncio.wait_for(closed.wait(), timeout=BOUND)
    # Sent, never completed: its outcome is unknown, not a reusable answer.
    assert _outcomes(ledger) == [(1, p.TRANSLATE_STAGE, "cancelled")]
    # The restart reaches the same request and refuses to send it again.
    with pytest.raises(PropagationRefused) as refused:
        await Worker(ledger, 2, _answering(sent)).refresh(MASTER)
    assert refused.value.code == "PRESENTATION_REFRESH_DISPATCH_UNRESOLVED"
    assert sent == [p.TRANSLATE_STAGE]  # nothing re-sent, no check bought
    assert _outcomes(ledger) == [(1, p.TRANSLATE_STAGE, "cancelled")]


@pytest.mark.asyncio
async def test_a_request_left_pending_by_a_dead_worker_blocks_every_re_send(ledger):
    with ledger() as db:
        db.add(PlanGenerationCall(job_id="refresh-job", refresh_id="r" * 32, attempt_no=1, call_index=0,
                                  stage=p.TRANSLATE_STAGE, outcome="pending", prompt_sha="unknown",
                                  reservation_token="pending-token"))
        db.commit()
    sent = []
    with pytest.raises(PropagationRefused) as refused:
        await Worker(ledger, 2, _answering(sent)).refresh(MASTER)
    assert refused.value.code == "PRESENTATION_REFRESH_DISPATCH_UNRESOLVED"
    assert sent == []


@pytest.mark.asyncio
async def test_a_refresh_with_no_time_left_sends_nothing():
    double = RefreshDouble()
    with pytest.raises(PropagationRefused) as refused:
        await asyncio.wait_for(propagate(
            master=MASTER, requested="ru", reuse={}, call=double,
            record=lambda *args: SimpleNamespace(), outcome=SimpleNamespace(calls=[]),
            deadline=time.monotonic() + 5.0), timeout=BOUND)
    assert refused.value.code == "PRESENTATION_REFRESH_NORMALIZATION_BUDGET"
    assert double.requests == []
