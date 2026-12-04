"""No vendor access: long-script admission, bounded faults and durable replay."""
from __future__ import annotations

from app.features.plan_generation.infrastructure.evidence_retriever import (
    record_call_audit,
)
from tests.fixture_schema import create_tables


def _record_like_production(store, row):
    """Record the way `PubMedEvidenceRetriever._record_query_audit` does:
    into the retriever's own list AND into the retrieval being captured."""
    store.append(row)
    record_call_audit(row)


import asyncio
import copy
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.features.plan_generation.application.candidate_recovery import (
    CandidateRecoveryError, CandidateRecoveryProvider, PendingDispatchUnresolved,
    lossless_request,
)
from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery, LLMRequest, LLMResponse
from app.features.plan_generation.domain.errors import (
    ContextOverflowError,
    LLMUpstreamError,
    ToolCallMissingError,
)
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    CheckpointEvidenceRetriever, SqlCandidateCheckpoint,
)


SCHEMA = {
    "type": "object", "required": ["facts"],
    "properties": {"facts": {"type": "array", "items": {"type": "string"}}},
    "additionalProperties": False,
}


def request():
    return LLMRequest(
        system=[{"text": "preserve every fact"}],
        user_message=json.dumps({"case": "medication 5 mg; right side; tail fact"}, indent=2),
        tool_schema=SCHEMA, tool_name="assess", generation_stage="assess_patient_context",
        routing_tier="economy", max_output_tokens=4096, deadline_s=120,
    )


def response():
    return LLMResponse(
        tool_input={"facts": ["right side", "medication 5 mg", "tail fact"]}, raw_text="",
        input_tokens=100, output_tokens=50, cache_read_tokens=5, cache_creation_tokens=0,
        latency_ms=10, model="approved-test-model", estimated_cost_usd=.01,
    )


class MemoryCheckpoint:
    def __init__(self):
        self.entries = {}
        self.reconciled = None

    async def read(self, key):
        return copy.deepcopy(self.entries.get(key))

    async def write(self, key, value):
        self.entries[key] = copy.deepcopy(value)

    async def completed(self, record, answer):
        return {**record, "state": "complete", "response": answer}

    async def response(self, record):
        return replace(record["response"], input_tokens=0, output_tokens=0, latency_ms=0,
                       estimated_cost_usd=0, replayed=True)

    async def reconcile(self, record):
        return self.reconciled


class SequenceProvider:
    def __init__(self, *values):
        self.values = list(values)
        self.requests = []

    async def call_with_tool(self, req):
        self.requests.append(req)
        result = self.values.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


async def no_sleep(_):
    pass


@pytest.mark.parametrize("language,word", [("en", "rehabilitation"), ("ru", "реабилитация"), ("uz", "reabilitatsiya"), ("uz-Cyrl", "реабилитация")])
def test_6000_word_narrative_survives_admission_and_json_compaction(language, word):
    from app.features.plan_generation.domain.entities import GeneratePlanCommand, PlanLanguage
    # The DOCTOR'S free text is admitted up to 900 words, byte-for-byte, and
    # refused above it (owner's rule, 2026-09-29) - never cut.
    admitted = (word + " ") * 892 + "FINAL: warfarin 2.5 mg; LEFT ankle; allergy penicillin"
    dto = GeneratePlanRequestDTO(patient_id=1, case_history_text=admitted, output_language=language)
    assert dto.case_history_text == admitted
    with pytest.raises(ValueError, match="CASE_HISTORY_TOO_LONG"):
        GeneratePlanRequestDTO(patient_id=1, case_history_text=(word + " ") * 6000, output_language=language)
    # The case the pipeline carries can still be far longer (attached documents,
    # Patient360 sources) and must survive the domain command and compaction.
    text = (word + " ") * 6000 + "FINAL: warfarin 2.5 mg; LEFT ankle; allergy penicillin"
    assert len(text) > 50000
    command = GeneratePlanCommand(doctor_id=1, clinic_id=1, patient_id=1, case_history_text=text, output_language=PlanLanguage.match(dto.output_language))
    assert command.case_history_text == text
    original = replace(request(), user_message=json.dumps({"case": text, "drugs": [f"drug {i}: {i}.5 mg" for i in range(30)]}, indent=4))
    compact = lossless_request(original)
    assert json.loads(compact.user_message) == json.loads(original.user_message)
    assert json.loads(compact.user_message)["case"].endswith("allergy penicillin")


def test_free_prose_and_string_whitespace_are_never_summarized_or_cut():
    req = replace(request(), user_message="A  very long sentence\n 5 mg RIGHT\nFINAL")
    assert lossless_request(req) == req
    req = replace(req, user_message=json.dumps({"case": req.user_message}, indent=4))
    assert json.loads(lossless_request(req).user_message)["case"] == json.loads(req.user_message)["case"]


@pytest.mark.asyncio
async def test_completed_stage_replays_after_restart_without_another_charge():
    store = MemoryCheckpoint()
    provider = SequenceProvider(response())
    first = await CandidateRecoveryProvider(provider, store).call_with_tool(request())
    replay = await CandidateRecoveryProvider(provider, store).call_with_tool(request())
    assert first.tool_input == replay.tool_input
    assert len(provider.requests) == 1
    assert replay.replayed and replay.estimated_cost_usd == 0 and replay.input_tokens == 0


@pytest.mark.asyncio
async def test_an_interrupted_dispatch_waits_for_a_receipt_without_rebilling():
    """Worker restart retains prior layers; unknown paid work is not repeated."""
    store = MemoryCheckpoint()
    provider = SequenceProvider(asyncio.CancelledError(), response())
    with pytest.raises(asyncio.CancelledError):
        await CandidateRecoveryProvider(provider, store).call_with_tool(request())
    for _ in range(3):
        with pytest.raises(PendingDispatchUnresolved):
            await CandidateRecoveryProvider(provider, store).call_with_tool(request())
    assert len(provider.requests) == 1
    assert next(iter(store.entries.values()))['state'] == 'pending'

@pytest.mark.asyncio
async def test_pending_with_durable_confirmed_response_reconciles_without_vendor():
    store = MemoryCheckpoint()
    provider = SequenceProvider(asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        await CandidateRecoveryProvider(provider, store).call_with_tool(request())
    store.reconciled = {"state": "complete", "response": response()}
    answer = await CandidateRecoveryProvider(provider, store).call_with_tool(request())
    assert answer.replayed and len(provider.requests) == 1


@pytest.mark.asyncio
async def test_a_timeout_is_the_layers_one_call_never_a_slower_model_or_a_second_request():
    """A TIMEOUT BUYS NOTHING MORE (owner, 2026-10-09: exactly three paid calls).

    This asserted a retry with a larger deadline and the same tier. Staging jobs
    2c1ae9d7 and 4606d4d4, 2026-09-07: an Uzbek-Cyrillic authoring attempt timed
    out at 240 s, its retry escalated to frontier and produced ZERO output tokens
    in 300 s as well: 540 seconds of a doctor's time, two billed calls, no plan.
    Now the timed-out request is the stage's one call: it surfaces as the
    timeout it is, with its checkpoint failed, and nothing is re-sent.
    """
    provider = SequenceProvider(TimeoutError(), response())
    store = MemoryCheckpoint()
    with pytest.raises(TimeoutError):
        await CandidateRecoveryProvider(provider, store, sleep=no_sleep).call_with_tool(request())
    [only] = provider.requests
    assert only.routing_tier == request().routing_tier
    assert json.loads(only.user_message) == json.loads(request().user_message)
    [record] = [e for k, e in store.entries.items() if k.startswith("llm:")]
    assert (record["state"], record["attempts"], record["error_type"]) == ("failed", 1, "TimeoutError")


@pytest.mark.asyncio
async def test_a_malformed_response_is_not_retried_on_any_tier():
    """Was: a reply that came back wrong is retried with a larger envelope on the same tier (C2)."""
    provider = SequenceProvider(replace(response(), tool_input={}), response())
    with pytest.raises(ToolCallMissingError):
        await CandidateRecoveryProvider(provider, MemoryCheckpoint(), sleep=no_sleep).call_with_tool(
            replace(request(), routing_tier="balanced")
        )
    [only] = provider.requests
    assert only.routing_tier == "balanced"


@pytest.mark.asyncio
async def test_a_schema_failure_delivers_no_value_and_buys_no_second_answer():
    """Was: a schema failure recovers on a retry. Nothing rewrites, repairs or
    re-buys a schema-invalid answer: the layer fails typed and no clinical value
    from it (or from an answer never bought) reaches the pipeline."""
    provider = SequenceProvider(replace(response(), tool_input={"facts": "medication 5 mg"}), response())
    with pytest.raises(ToolCallMissingError, match="required schema"):
        await CandidateRecoveryProvider(provider, MemoryCheckpoint(), sleep=no_sleep).call_with_tool(request())
    assert len(provider.requests) == 1


@pytest.mark.asyncio
async def test_persisted_recovery_budget_is_not_reset_by_worker_restart():
    store = MemoryCheckpoint()
    provider = SequenceProvider(TimeoutError(), TimeoutError(), TimeoutError())
    with pytest.raises(TimeoutError):
        await CandidateRecoveryProvider(provider, store, sleep=no_sleep).call_with_tool(request())
    with pytest.raises(CandidateRecoveryError):
        await CandidateRecoveryProvider(provider, store, sleep=no_sleep).call_with_tool(request())
    assert len(provider.requests) == 1, "the restart bought nothing: the one call is spent"


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [ContextOverflowError("all safe windows exhausted"), LLMUpstreamError("provider chain exhausted")])
async def test_overflow_and_exhausted_provider_chain_are_not_retried_identically(error):
    provider = SequenceProvider(error)
    with pytest.raises(type(error)):
        await CandidateRecoveryProvider(provider, sleep=no_sleep).call_with_tool(request())
    assert len(provider.requests) == 1


@pytest.mark.asyncio
async def test_evidence_snapshot_preserves_query_ids_passage_and_empty_result():
    class Retriever:
        calls = 0
        query_audit = []

        async def retrieve(self, query):
            self.calls += 1
            _record_like_production(self.query_audit, {"query_id": query.query_id, "latency_ms": 12})
            return [] if query.query_id == "empty" else [EvidenceArticle(
                pmid="12345678", title="stroke swallowing", journal="J", year="2026", url="https://pubmed.ncbi.nlm.nih.gov/12345678/",
                passage="Complete reported evidence passage", query_ids=(query.query_id,),
            )]
    store, inner = MemoryCheckpoint(), Retriever()
    first = CheckpointEvidenceRetriever(inner, store)
    query = EvidenceQuery(condition="stroke", intervention="swallowing safety", query_id="Q8")
    expected = await first.retrieve(query)
    await first.retrieve(replace(query, query_id="empty"))
    resumed = CheckpointEvidenceRetriever(inner, store)
    assert await resumed.retrieve(query) == expected
    assert await resumed.retrieve(replace(query, query_id="empty")) == []
    assert inner.calls == 2 and resumed.query_audit[0]["query_id"] == "Q8"


def test_checkpoint_identity_rejects_different_policy_or_request():
    store = SqlCandidateCheckpoint(subject={"job_id": "job", "patient_id": 1, "clinic_id": 2, "doctor_id": 3}, policy_hash="policy", worker_id="worker")
    row = SimpleNamespace(request_hash="request", candidate_checkpoint_json=None)
    document = store._document(row)
    row.candidate_checkpoint_json = document
    assert store._document(row) == document
    row.request_hash = "changed"
    with pytest.raises(CandidateRecoveryError):
        store._document(row)
    row.request_hash = "request"
    store.policy_hash = "new-policy"
    with pytest.raises(CandidateRecoveryError):
        store._document(row)


def test_candidate_output_context_uses_model_capacity_when_answer_requires_more():
    from app.features.plan_generation.application.context_estimator import estimate, limits_for

    args = dict(stage="author_grounded_rehabilitation_plan", model="gpt-5.6-sol", system_blocks=[],
                user_message="case", tool_schema={}, visible_need=18000)
    legacy = estimate(**args)
    adaptive = estimate(**args, wire_cap=limits_for(args["model"]).max_output)
    assert legacy.output_ceiling == 24576
    assert 24576 < adaptive.output_ceiling <= 65536
    assert adaptive.fits


def test_technical_failure_cannot_be_labelled_clinical_hold():
    from app.features.plan_generation.application.candidate_pipeline import CandidateOutcome
    from app.features.plan_generation.application.candidate_runner import CandidateTechnicalFailure, to_generation_outcome
    from app.services.generation_episode import class_for_code

    with pytest.raises(CandidateTechnicalFailure) as error:
        to_generation_outcome(CandidateOutcome(disposition="TECHNICAL_FAILURE", artifact=None, failure="dispatch_unresolved"), "en")
    assert error.value.code == "CANDIDATE_TECHNICAL_FAILURE:dispatch_unresolved"
    assert "held for clinical review" not in str(error.value)
    assert class_for_code(error.value.code) == "validation"


@pytest.mark.asyncio
async def test_sql_checkpoint_references_ledger_and_enforces_owner_lease(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.db import database
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.plan_generation_call import PlanGenerationCall
    from app.features.plan_generation.application.call_ledger import prompt_sha

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    from app.models.plan_generation_event import PlanGenerationEvent

    # Events too: reconciliation reads the job's episode floor (C5 retries).
    create_tables(
        engine,
        [PlanGenerationJob.__table__, PlanGenerationCall.__table__, PlanGenerationEvent.__table__],
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)
    subject = {"job_id": "same-job", "patient_id": 1, "clinic_id": 2, "doctor_id": 3}
    with factory() as db:
        db.add(PlanGenerationJob(id="same-job", patient_id=1, clinic_id=2, doctor_id=3,
                                request_payload={"case": "private clinical text"}, request_hash="request",
                                status="running", worker_id="worker"))
        db.commit()
        call = PlanGenerationCall(job_id="same-job", stage=request().generation_stage, prompt_sha=prompt_sha(request()),
                                  outcome="completed", response_json=response().tool_input, model="approved-test-model")
        db.add(call)
        db.commit()
        call_id = call.id
    checkpoint = SqlCandidateCheckpoint(subject=subject, policy_hash="policy", worker_id="worker")
    record = {"state": "pending", "attempts": 1, "prompt_sha": prompt_sha(request()), "stage": request().generation_stage, "schema": SCHEMA}
    completed = await checkpoint.completed(record, response())
    assert completed["call_id"] == call_id and "response" not in completed
    await checkpoint.write("stage", completed)
    resumed = SqlCandidateCheckpoint(subject=subject, policy_hash="policy", worker_id="worker")
    answer = await resumed.response(await resumed.read("stage"))
    assert answer.tool_input == response().tool_input and answer.replayed and answer.input_tokens == 0
    # A refusal of the claim, not a technical failure: ClaimNotCurrentError is a
    # BaseException the pipeline's handlers let through to the worker's quiet stop.
    from app.features.plan_generation.infrastructure.call_recorder import ClaimNotCurrentError

    for changes in ({"patient_id": 99}, {"clinic_id": 99}, {"doctor_id": 99}):
        stranger = SqlCandidateCheckpoint(subject={**subject, **changes}, policy_hash="policy", worker_id="worker")
        with pytest.raises(ClaimNotCurrentError):
            await stranger.read("stage")
    stale = SqlCandidateCheckpoint(subject=subject, policy_hash="policy", worker_id="expired-worker")
    with pytest.raises(ClaimNotCurrentError):
        await stale.write("stage", completed)
    with factory() as db:
        row = db.get(PlanGenerationJob, "same-job")
        row.status = "succeeded"
        db.commit()
    with pytest.raises(ClaimNotCurrentError):
        await resumed.write("stage", completed)
    engine.dispose()


@pytest.mark.asyncio
async def test_restart_between_author_and_verifier_reuses_first_two_layers(monkeypatch):
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointExerciseRepo
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_three_stage_pipeline import CASE

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    store = MemoryCheckpoint()
    provider = SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS))
    evidence = BenchEvidence()
    registry = BenchExerciseRepo(pool=bench_pool(24))

    def pipeline():
        return CandidatePipeline(
            llm=CandidateRecoveryProvider(provider, store, sleep=no_sleep),
            evidence_retriever=CheckpointEvidenceRetriever(evidence, store),
            exercise_repo=CheckpointExerciseRepo(registry, store),
            policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
        )

    async def interrupted_progress(stage):
        if stage == "verify_complete_artifact":
            raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await pipeline().run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"], report_progress=interrupted_progress)
    before = len(provider.calls)
    assert before == 2
    resumed = await pipeline().run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    assert resumed.disposition == "PROCEED"
    assert len(provider.calls) == 3
    assert resumed.logical_stage_count == 3 and resumed.physical_calls == 1
    assert sum(call.replayed for call in resumed.calls) == 2


@pytest.mark.asyncio
async def test_6000_word_cyrillic_tail_and_polypharmacy_reach_exact_vendor_payload():
    from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
    from tests.features.plan_generation.infrastructure.test_openai_responses_structured import _Client, _response

    clinical = {
        "case": "реабилитация " * 6000 + "FINAL LEFT ankle, allergy penicillin",
        "medications": [{"name": f"medication{i}", "dose": f"{i}.5 mg", "frequency": "twice daily"} for i in range(30)],
    }
    client = _Client(_response(response().tool_input))
    provider = OpenAILLMProvider(client=client, model="gpt-5.6-sol", api_key="test")
    req = replace(request(), user_message=json.dumps(clinical, ensure_ascii=False, indent=4),
                  generation_stage="author_grounded_rehabilitation_plan", max_output_tokens=18000)
    await CandidateRecoveryProvider(provider, sleep=no_sleep).call_with_tool(req)
    sent = client.responses.kwargs
    assert len(client.responses.calls) == 1
    assert json.loads(sent["input"]) == clinical
    assert len(json.loads(sent["input"])["medications"]) == 30
    assert sent["max_output_tokens"] > 24576
