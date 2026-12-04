"""A doctor's retry resumes the same job from its checkpoint, re-dispatching
only the failed layer; a retry after a contract change re-runs every layer; a
release keeps its attempt budget (program C5, durability review F4/F7)."""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.application.technical_failure import technical_failure_summary
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    CheckpointContractChanged,
    SqlCandidateCheckpoint,
    reset_for_retry,
)
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs.recovery import (
    recover_orphaned_jobs,
    release_jobs_for_shutdown,
)
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.services.generation_episode import class_for_code
from tests.support import code_only
from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint, no_sleep
from tests.fixture_schema import create_tables


@pytest.fixture
def db():
    # StaticPool + check_same_thread=False: SqlJobRepo writes through db_in_thread.
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine, [PlanGenerationEvent.__table__, PlanGenerationJob.__table__]
    )
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


def _running(db, job_id: str, **columns) -> None:
    db.add(
        PlanGenerationJob(
            id=job_id,
            doctor_id=1,
            clinic_id=1,
            request_payload={"case_history_text": "x", "output_language": "en"},
            request_hash=f"h_{job_id}",
            status="running",
            created_at=datetime.now(timezone.utc),
            **columns,
        )
    )
    db.commit()


class ContractCheckpoint(MemoryCheckpoint):
    """MemoryCheckpoint under SqlCandidateCheckpoint's identity rule: entries a
    build wrote refuse to replay under another build's contract."""

    def __init__(self, contract: str):
        super().__init__()
        self.contract = contract
        self.written_under: str | None = None

    def _same_contract(self) -> None:
        if self.written_under not in (None, self.contract):
            raise CheckpointContractChanged("checkpointed under an older contract")

    async def read(self, key):
        self._same_contract()
        return await super().read(key)

    async def write(self, key, value):
        self._same_contract()
        self.written_under = self.contract
        await super().write(key, value)


def _bench(monkeypatch):
    """The replay pipeline of tests/unit/test_candidate_durable_recovery.py:351-387,
    with a provider whose authoring layer times out. No paid call."""
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.candidate_recovery import (
        CandidateRecoveryProvider,
    )
    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        CheckpointEvidenceRetriever,
        CheckpointExerciseRepo,
    )
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_three_stage_pipeline import CASE

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    healthy = SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS))
    evidence = BenchEvidence()
    registry = BenchExerciseRepo(pool=bench_pool(24))

    class AuthoringTimesOut:
        async def call_with_tool(self, req):
            if req.generation_stage == "author_grounded_rehabilitation_plan":
                raise TimeoutError("authoring exceeded its deadline")
            return await healthy.call_with_tool(req)

    async def run(llm, store, steps=None):
        pipeline = CandidatePipeline(
            llm=CandidateRecoveryProvider(llm, store, sleep=no_sleep),
            evidence_retriever=CheckpointEvidenceRetriever(evidence, store),
            exercise_repo=CheckpointExerciseRepo(registry, store),
            policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
            provider_name="bench",
        )

        async def progress(step):  # what the worker writes to progress_step
            if steps is not None:
                steps.append(step)

        return await pipeline.run(
            case_text=CASE,
            target_language="en",
            source_ids=["src-1", "src-2"],
            report_progress=progress,
        )

    return healthy, AuthoringTimesOut(), run


async def test_a_retry_re_dispatches_only_the_failed_layer_and_only_once(monkeypatch):
    healthy, authoring_times_out, run = _bench(monkeypatch)
    store = MemoryCheckpoint()

    first = await run(authoring_times_out, store)
    assert first.disposition == "TECHNICAL_FAILURE"
    assert [call.stage for call in healthy.calls] == ["assess_patient_context"]
    failed_keys = [key for key, entry in store.entries.items() if entry.get("state") == "failed"]
    assert [key.split(":")[1] for key in failed_keys] == ["author_grounded_rehabilitation_plan"]

    # Replayed as it stands, the failed record reproduces its own failure: the
    # provider resumes from its state and attempts and dispatches nothing.
    before = len(healthy.calls)
    replayed = await run(healthy, store)
    assert replayed.disposition == "TECHNICAL_FAILURE"
    assert healthy.calls[before:] == []

    # The timed-out author was its layer's one call: no technical retry was
    # made, so no retry claim exists (three paid calls, owner 2026-10-09).
    assert not any(key.startswith("retry:") for key in store.entries)

    # Exactly what POST /jobs/{id}/retry does to the job's checkpoint.
    document, resets, start = reset_for_retry(
        {"entries": store.entries},
        error_code="LLM_TIMEOUT",
        progress_step="author_grounded_rehabilitation_plan",
    )
    store.entries = document["entries"]
    assert start == "authoring"
    assert [reset["key"] for reset in resets] == failed_keys
    assert all(reset["attempts"] >= 1 and reset["error_type"] == "TimeoutError" for reset in resets)

    # Below the pipeline, with no recorder, the reset layer is dispatched once.
    # In a job the recorder refuses that second author request (the stage made
    # its one call) and the retry admission refuses the retry before it spends
    # anything (test_generation_condition_enforces_the_call_contract::
    # test_a_failed_paid_layer_gets_no_manual_retry_that_would_repeat_it); what
    # this pins is the checkpoint: the completed layer is never paid for twice.

    resumed = await run(healthy, store)
    assert resumed.disposition == "PROCEED"
    bought_again = [call.stage for call in healthy.calls[before:]]
    assert "assess_patient_context" not in bought_again, "a completed layer was paid for twice"
    assert bought_again.count("author_grounded_rehabilitation_plan") == 1, (
        "the reset layer gets exactly one fresh dispatch"
    )


async def test_a_retry_re_authors_a_plan_whose_complete_content_was_refused(monkeypatch):
    """No call failed: the pipeline refused what a complete author call wrote
    (review Important 1). Replayed as it stands, the checkpoint reproduces the
    refusal; the retry re-authors from the job's progress_step."""
    healthy, _, run = _bench(monkeypatch)

    class CitesAnExerciseTheRegistryNeverOffered:
        # An invented PMID on an exercise: a content refusal that still stops
        # the run. (An unoffered exercise id no longer does: owner decision
        # V2-N1 withholds that exercise with a doctor finding.)
        async def call_with_tool(self, req):
            answer = await healthy.call_with_tool(req)
            if req.generation_stage == "author_grounded_rehabilitation_plan":
                exercise = answer.tool_input["plan"]["phases"][0]["exercises"][0]
                exercise["evidence_pmids"] = ["99999999"]
            return answer

    store, steps = MemoryCheckpoint(), []
    first = await run(CitesAnExerciseTheRegistryNeverOffered(), store, steps)
    assert (first.disposition, first.failure) == ("TECHNICAL_FAILURE", "unknown_id_referenced")
    assert not [entry for entry in store.entries.values() if entry.get("state") == "failed"]

    before = len(healthy.calls)
    assert (await run(healthy, store)).failure == "unknown_id_referenced"
    assert healthy.calls[before:] == [], "replayed as it stands, nothing is dispatched"
    assert steps[-1] == "validate_prescriptions"

    document, _resets, start = reset_for_retry(
        {"entries": store.entries},
        error_code="CANDIDATE_TECHNICAL_FAILURE:unknown_id_referenced",
        progress_step=steps[-1],
    )
    store.entries = document["entries"]
    assert start == "authoring"
    resumed = await run(healthy, store)
    assert resumed.disposition == "PROCEED"
    bought_again = [call.stage for call in healthy.calls[before:]]
    assert "assess_patient_context" not in bought_again, "a layer it keeps was paid for twice"
    assert bought_again.count("author_grounded_rehabilitation_plan") == 1


def test_prescription_validation_reset_preserves_budget_and_completed_inputs():
    entries = {
        "llm:assess_patient_context:a": {"state": "complete"},
        "evidence:b": {"state": "complete"},
        "llm:author_grounded_rehabilitation_plan:c": {"state": "complete"},
        "llm:verify_complete_artifact:d": {"state": "complete"},
        "physical_call_budget": {"used": 3, "limit": 6},
    }
    document = {"entries": entries, "episode_floor": 15}
    reset, _, start = reset_for_retry(
        document,
        error_code="CANDIDATE_TECHNICAL_FAILURE:unknown_id_referenced",
        progress_step="validate_prescriptions",
    )
    assert start == "authoring"
    assert set(reset["entries"]) == {
        "llm:assess_patient_context:a",
        "evidence:b",
        "physical_call_budget",
    }
    assert reset["entries"]["physical_call_budget"] == {"used": 3, "limit": 6}
    assert reset["episode_floor"] == 15


@pytest.mark.parametrize("unfinished_count", [1, 2])
def test_minimum_retry_counts_failed_verifier_batches_beside_completed_sibling(unfinished_count):
    from app.features.plan_generation.infrastructure.candidate_checkpoint import minimum_retry_calls

    entries = {
        "llm:assess_patient_context:a": {"state": "complete"},
        "llm:author_grounded_rehabilitation_plan:b": {"state": "complete"},
        "llm:verify_complete_artifact:c": {"state": "complete"},
        **{
            f"llm:verify_complete_artifact:failed{i}": {"state": "failed"}
            for i in range(unfinished_count)
        },
    }
    assert (
        minimum_retry_calls(
            {"entries": entries},
            error_code="PROVIDER_TIMEOUT",
            progress_step="verify_complete_artifact",
        )
        == unfinished_count
    )


async def test_a_retry_after_a_contract_change_re_buys_only_what_changed(monkeypatch):
    """Owner decision OM-5 (was: every layer re-run). A deploy that changed no
    request the pipeline makes re-buys nothing that completed; the failed
    layer is bought once."""
    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        carry_forward_for_new_contract,
    )

    healthy, authoring_times_out, run = _bench(monkeypatch)
    store = ContractCheckpoint("build-1")
    await run(authoring_times_out, store)
    assert [call.stage for call in healthy.calls] == ["assess_patient_context"]

    store.contract = "build-2"  # a deploy changed a prompt, a schema or the policy
    stale = await run(healthy, store)
    assert stale.disposition == "TECHNICAL_FAILURE"
    assert stale.technical_failure["code"] == "CONTRACT_CHANGED"
    assert len(healthy.calls) == 1, "nothing is replayed or bought under a stale contract"

    # Exactly what POST /jobs/{id}/retry does to a CONTRACT_CHANGED job.
    carried, kept = carry_forward_for_new_contract({"identity": {}, "entries": store.entries})
    store.entries, store.written_under = carried["entries"], None
    assert [key.split(":")[1] for key in kept] == ["assess_patient_context"]
    rerun = await run(healthy, store)
    assert rerun.disposition == "PROCEED"
    bought_again = [call.stage for call in healthy.calls[1:]]
    assert bought_again.count("assess_patient_context") == 0, (
        "a completed call whose request did not change was bought again"
    )
    assert bought_again.count("author_grounded_rehabilitation_plan") == 1


async def test_a_retry_after_a_contract_change_re_buys_a_changed_stage(monkeypatch):
    """The other direction: the new build asks the assessment differently, so
    its carried answer is not matched and the layer is bought under the new
    request."""
    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        carry_forward_for_new_contract,
    )

    healthy, authoring_times_out, run = _bench(monkeypatch)
    store = ContractCheckpoint("build-1")
    await run(authoring_times_out, store)
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline

    build_1_prompt = CandidatePipeline._assessment_prompt
    monkeypatch.setattr(
        CandidatePipeline,
        "_assessment_prompt",
        lambda self: build_1_prompt(self) + " (build-2 wording)",
    )
    carried, _ = carry_forward_for_new_contract({"identity": {}, "entries": store.entries})
    store.entries, store.written_under, store.contract = carried["entries"], None, "build-2"
    await run(healthy, store)
    bought_again = [call.stage for call in healthy.calls[1:]]
    assert bought_again.count("assess_patient_context") == 1


def test_a_checkpoint_from_an_older_contract_fails_as_a_retryable_contract_change():
    store = SqlCandidateCheckpoint(
        subject={"job_id": "job", "patient_id": 1, "clinic_id": 2, "doctor_id": 3},
        policy_hash="policy",
        worker_id="worker",
    )
    row = SimpleNamespace(request_hash="request", candidate_checkpoint_json=None)
    row.candidate_checkpoint_json = store._document(row)
    store.contract_hash = "a-later-build"
    with pytest.raises(CheckpointContractChanged) as changed:
        store._document(row)
    assert technical_failure_summary(changed.value)["code"] == "CONTRACT_CHANGED"
    assert class_for_code("CONTRACT_CHANGED") == "transient"  # C5: technical, retryable
    # The retry's discard is enough: the new build starts an empty checkpoint
    # under its own contract.
    row.candidate_checkpoint_json = None
    fresh = store._document(row)
    assert fresh["entries"] == {} and fresh["identity"]["contract_hash"] == "a-later-build"


_ASSESS = "llm:assess_patient_context:a1"
_AUTHOR = "llm:author_grounded_rehabilitation_plan:b2"
_VERIFY_A = "llm:verify_complete_artifact:c3"
_VERIFY_B = "llm:verify_complete_artifact:c4"
_REPAIR = "llm:repair_rejected_artifact_paths:d5"
_SNAPSHOTS = {
    "evidence:e6": {"articles": [], "audit": []},
    "registry:vocabulary": {"body_regions": []},
}


# What a retry keeps of the snapshots: never the registry's (OM-6: the retry
# reads the catalogue as it is now; these pins kept it before that fix).
_KEPT_SNAPSHOTS = {key for key in _SNAPSHOTS if not key.startswith("registry:")}


def _checkpoint(**entries) -> dict:
    return {"identity": {"job_id": "job"}, "entries": {**_SNAPSHOTS, **entries}}


def test_a_reset_layer_loses_its_retry_claim_and_its_refused_record():
    # Batch B was refused a retry because batch A had spent the layer's one (C2).
    document = _checkpoint(
        **{
            _ASSESS: {"state": "complete", "attempts": 2},
            "retry:assess_patient_context": {"key": _ASSESS},
            _AUTHOR: {"state": "complete", "attempts": 1},
            _VERIFY_A: {"state": "complete", "attempts": 2},
            _VERIFY_B: {
                "state": "failed",
                "attempts": 1,
                "error_type": "TimeoutError",
                "retry_refused": True,
                "retry_refused_reason": "STAGE_RETRY_SPENT",
            },
            "retry:verify_complete_artifact": {"key": _VERIFY_A},
        }
    )
    # A failed record decides, whatever the progress step says (rule a).
    resumed, resets, start = reset_for_retry(
        document, error_code="LLM_TIMEOUT", progress_step="repair_rejected_artifact_paths"
    )
    assert set(resumed["entries"]) == _KEPT_SNAPSHOTS | {
        _ASSESS,
        "retry:assess_patient_context",
        _AUTHOR,
        _VERIFY_A,
    }, "the refused record and the layer's retry claim are gone; other layers keep theirs"
    assert resets == [{"key": _VERIFY_B, "attempts": 1, "error_type": "TimeoutError"}]
    assert start == "verification"
    assert resumed["identity"] == document["identity"]


_AUTHORED = {
    _ASSESS: {"state": "complete", "attempts": 1},
    _AUTHOR: {"state": "complete", "attempts": 2},
    "retry:author_grounded_rehabilitation_plan": {"key": _AUTHOR},
    _VERIFY_A: {"state": "complete", "attempts": 1},
    _REPAIR: {"state": "complete", "attempts": 1},
}


@pytest.mark.parametrize(
    "error_code,progress_step",
    [
        # The job rows' real codes, with the lowercase FailureKind value
        # (candidate_runner.to_generation_outcome), at the step each is decided
        # at. A phase emptied entirely by pruning also stops as claim_unverified
        # (validate_plan_body), after verification.
        ("CANDIDATE_TECHNICAL_FAILURE:claim_unverified", "verify_complete_artifact"),
        ("CANDIDATE_TECHNICAL_FAILURE:claim_unverified", "repair_rejected_artifact_paths"),
        ("CANDIDATE_TECHNICAL_FAILURE:repair_failed", "repair_rejected_artifact_paths"),
        ("CANDIDATE_TECHNICAL_FAILURE:registry_binding_missing", "repair_rejected_artifact_paths"),
        ("CANDIDATE_TECHNICAL_FAILURE:missing_required_fields", "verify_complete_artifact"),
    ],
)
def test_content_judged_in_verification_is_authored_content(error_code, progress_step):
    resumed, resets, start = reset_for_retry(
        _checkpoint(**_AUTHORED), error_code=error_code, progress_step=progress_step
    )
    assert start == "authoring"
    assert set(resumed["entries"]) == _KEPT_SNAPSHOTS | {_ASSESS}, (
        "layer 1 and the evidence replay free; replaying the authored plan would repeat the failure"
    )
    assert resets == [
        {"key": _AUTHOR, "attempts": 2, "error_type": None},
        {"key": _VERIFY_A, "attempts": 1, "error_type": None},
        {"key": _REPAIR, "attempts": 1, "error_type": None},
    ]


@pytest.mark.parametrize(
    "error_code",
    [
        "CANDIDATE_TECHNICAL_FAILURE:evidence_unavailable",  # the job row's real code
        # Matched case-normalised, as class_for_code matches.
        "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_UNAVAILABLE",
        " candidate_technical_failure:Evidence_Unavailable ",
        "CANDIDATE_HELD:AUTHOR_ABSTAINED:EVIDENCE_UNAVAILABLE",  # the legacy held code
    ],
)
def test_an_author_without_usable_evidence_searches_again(error_code):
    resumed, _resets, start = reset_for_retry(
        _checkpoint(**_AUTHORED),
        error_code=error_code,
        progress_step="author_grounded_rehabilitation_plan",
    )
    assert start == "evidence"
    assert set(resumed["entries"]) == {_ASSESS}  # OM-6: no registry snapshot survives a retry


def test_a_step_no_layer_writes_resets_nothing():
    # A job that failed at a lifecycle step (C3: no layer writes it) judged no
    # content, so it has nothing to re-buy. A content code, not a runtime one,
    # so the step branch decides (a runtime code resets nothing before it).
    document = _checkpoint(**{_ASSESS: {"state": "complete", "attempts": 1}})
    # Nothing re-bought; only the registry snapshot goes (OM-6).
    without_registry = {
        **document,
        "entries": {k: v for k, v in document["entries"].items() if not k.startswith("registry:")},
    }
    assert reset_for_retry(
        document, error_code="CANDIDATE_TECHNICAL_FAILURE", progress_step="queued"
    ) == (
        without_registry,
        [],
        None,
    )


async def test_a_released_job_keeps_its_attempt_budget(db):
    _running(
        db,
        "deployed-thrice",
        worker_id="me",
        heartbeat_at=datetime.now(timezone.utc),
        attempt_count=1,
    )
    repo = SqlJobRepo(db)
    for _ in range(3):  # three routine deploys, each followed by a re-claim
        assert release_jobs_for_shutdown(db, worker_id="me") == 1
        assert await repo.mark_running(job_id="deployed-thrice", worker_id="me") is True
    db.expire_all()
    assert db.get(PlanGenerationJob, "deployed-thrice").attempt_count == 4
    db.query(PlanGenerationJob).filter_by(id="deployed-thrice").update(
        {"heartbeat_at": datetime.now(timezone.utc) - timedelta(hours=1)}
    )
    db.commit()
    scheduled: list[str] = []
    result = recover_orphaned_jobs(
        db, schedule=lambda job_id, payload: scheduled.append(job_id), statuses=("running",)
    )
    assert result.failed == [], (
        "three deploys spent the attempt budget of a job that never misbehaved"
    )
    assert scheduled == ["deployed-thrice"]


def test_a_shutdown_release_tags_only_the_rows_it_released(db):
    _running(db, "mine", worker_id="me", heartbeat_at=datetime.now(timezone.utc), attempt_count=1)
    db.add(
        PlanGenerationJob(
            id="waiting-elsewhere",
            doctor_id=1,
            clinic_id=1,
            request_payload={},
            request_hash="h_waiting",
            status="queued",
            progress_step="awaiting_restart",
            created_at=datetime.now(timezone.utc),
        )
    )
    db.commit()
    assert release_jobs_for_shutdown(db, worker_id="me") == 1
    tagged = {
        row.job_id
        for row in db.query(PlanGenerationEvent).filter_by(event_type="released_for_shutdown")
    }
    assert tagged == {"mine"}, (
        "a release event hands the job a free claim; only its own rows get one"
    )


async def test_a_failure_written_outside_the_worker_leaves_no_stale_self_report(db):
    # A retried job still holds its first failure's trace; a later failure that
    # writes none of its own must not show that one under another code.
    db.add(
        PlanGenerationJob(
            id="retried",
            doctor_id=1,
            clinic_id=1,
            request_payload={},
            request_hash="h_retried",
            status="queued",
            failure_trace_json={"self_report": {"stage_reached": "assess_patient_context"}},
        )
    )
    db.commit()
    assert await SqlJobRepo(db).fail_unclaimed(
        job_id="retried", code="CLINICAL_DOCUMENT_UNAVAILABLE", message="missing"
    )
    db.expire_all()
    assert db.get(PlanGenerationJob, "retried").failure_trace_json is None


def test_boot_leaves_queued_jobs_to_the_dispatcher():
    """Boot recovery swept `running` rows only; it could never run, and boot now
    recovers nothing: the dispatcher claims queued rows, the sweep adopts
    orphans (review M8)."""
    import app.main as main

    assert "recover_orphaned_jobs(" not in code_only(inspect.getsource(main.lifespan))


def test_the_new_build_adopts_a_carried_checkpoint_only_for_the_same_request():
    """The real SqlCandidateCheckpoint re-stamps a carried-forward document under
    its own hashes (OM-5), and still refuses one from another request."""
    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        carry_forward_for_new_contract,
    )

    old = SqlCandidateCheckpoint(
        subject={"job_id": "job", "patient_id": 1, "clinic_id": 2, "doctor_id": 3},
        policy_hash="policy-1",
        worker_id="worker",
    )
    row = SimpleNamespace(request_hash="request", candidate_checkpoint_json=None)
    document = old._document(row)
    document["entries"]["llm:assess_patient_context:a1"] = {"state": "complete", "call_id": 1}
    carried, _ = carry_forward_for_new_contract(document)

    new = SqlCandidateCheckpoint(
        subject={"job_id": "job", "patient_id": 1, "clinic_id": 2, "doctor_id": 3},
        policy_hash="policy-2",
        worker_id="worker",
    )
    new.contract_hash = "build-2"
    row.candidate_checkpoint_json = carried
    adopted = new._document(row)
    assert adopted["identity"]["contract_hash"] == "build-2"
    assert adopted["identity"]["policy_hash"] == "policy-2"
    assert "llm:assess_patient_context:a1" in adopted["entries"]

    other = SimpleNamespace(request_hash="another-request", candidate_checkpoint_json=carried)
    with pytest.raises(Exception) as refused:
        new._document(other)
    assert not isinstance(refused.value, CheckpointContractChanged)
