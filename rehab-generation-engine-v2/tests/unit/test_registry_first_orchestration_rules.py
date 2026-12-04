"""The registry-first orchestrator's server rules, one at a time (SPEC-ORCHESTRATOR,
SPEC-NO-INVENTED-EXERCISES, SPEC-FORCE-MATCH; owner design 2026-10-05).

Identities, membership, citations and the call cap only: no clinical rule.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.dispatch_budget import (
    MAX_PHYSICAL_CALLS_PER_JOB,
    LogicalCallContractRefused,
    PhysicalCallCapReached,
    physical_call_cap,
    physical_calls_available,
)
from app.features.plan_generation.application.generation_condition import (
    RETIRED_GAP_CONTINUATION_STAGE as GAP_CONTINUATION_STAGE,
)
from app.features.plan_generation.application.pipeline import registry_orchestration as ro
from tests._reference_rows import ledgers_open_for_claimed_jobs
from tests.fixture_schema import create_tables

BY_NEED = [
    {"need_id": "a", "query": "q a", "origin_ids": ["case_history"],
     "candidates": [{"exercise_id": "R1", "rank": 1, "has_video": True}, {"exercise_id": "R2", "rank": 2, "has_video": False}]},
    {"need_id": "b", "query": "q b", "origin_ids": [],
     "candidates": [{"exercise_id": "R3", "rank": 1, "has_video": False}]},
]


def _plan(*exercises):
    return {"phases": [{"phase_number": 1, "exercises": [dict(e) for e in exercises]}]}


# ── Call 1 names what to search ────────────────────────────────────────────


def test_retrieval_needs_are_normalised_and_bounded():
    rows = [{"need_id": "a", "query": "  sit  to stand ", "origin_ids": ["s1", ""]},
            {"need_id": "a", "query": "duplicate id"}, {"need_id": "", "query": "no id"},
            {"need_id": "c", "query": "   "}, *({"need_id": f"n{i}", "query": "x" * 400} for i in range(30))]
    needs = ro.retrieval_needs({"retrieval_needs": rows})
    assert needs[0] == {"need_id": "a", "query": "sit to stand", "origin_ids": ["s1"]}
    # A reused id is searched under its own suffixed id, never dropped (SILENT-6).
    assert needs[1] == {"need_id": "a~2", "query": "duplicate id", "origin_ids": []}
    assert len(needs) == ro.MAX_RETRIEVAL_NEEDS
    assert all(len(n["query"]) <= ro.MAX_NEED_QUERY_CHARS for n in needs)
    assert ro.retrieval_needs({}) == [] and ro.retrieval_needs(None) == []


def test_the_bound_matches_the_retrieval_service():
    from app.features.plan_generation.infrastructure import registry_retrieval

    assert ro.MAX_RETRIEVAL_NEEDS == registry_retrieval.MAX_NEEDS
    assert ro.MAX_NEED_QUERY_CHARS == registry_retrieval.MAX_QUERY_CHARS


def test_call_one_schema_asks_for_needs_without_breaking_recorded_answers():
    """REWRITTEN (E4, NEED-1): this pinned the prompt sentence "name each
    documented exercise need", the closed task-only need list behind staging
    8b29f360 (no quadriceps/ROM need for quadriceps 3/5), 092c21f0 (no COPD,
    nutrition or strength need) and bdd24020 (no cognition/mood/caregiver need).
    It now pins "each documented need" (two ICF levels, served_by) and still
    pins that recorded answers stay valid."""
    from app.features.plan_generation.application.assessment_source_contract import assessment_schema
    from app.features.plan_generation.application.llm_functions import (
        ASSESS_PATIENT_CONTEXT_PROMPT,
        PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
    )

    needs = PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["retrieval_needs"]
    assert needs["maxItems"] == 24
    assert needs["items"]["properties"]["query"]["maxLength"] == 300
    assert "pattern" in needs["items"]["properties"]["query"]
    assert "retrieval_needs" not in PATIENT_CONTEXT_ASSESSMENT_SCHEMA["required"]
    assert "For retrieval_needs, name each documented need" in ASSESS_PATIENT_CONTEXT_PROMPT
    for key in ("need_level", "served_by", "fact_ids"):
        assert key not in needs["items"]["required"], key
    bound = assessment_schema(["case_history"])
    assert bound["properties"]["retrieval_needs"]["items"]["properties"]["origin_ids"]["items"]["enum"] == ["case_history"]


def test_an_invented_origin_id_in_a_need_is_an_invented_id():
    from app.features.plan_generation.application.pipeline.assessment import ids_referenced_by_assessment

    assert "invented" in ids_referenced_by_assessment(
        {"retrieval_needs": [{"need_id": "a", "query": "q", "origin_ids": ["invented"]}]}
    )


# ── Call 2 decides per need ────────────────────────────────────────────────


def test_the_wire_is_one_schema_for_every_job_and_the_server_binds_each_need():
    """REWRITTEN (S8). This test pinned the per-need enums on the wire (need_id and each
    need's registry ids, array sized to the need count). The strict schema heads the
    provider's cached prefix and the routing key was hashed from it, so that binding made
    every author request unique: 0 cached tokens on 4/4 staging author calls
    (staging-probes/S8/before.txt; prefix_diff: first difference at
    $.properties.need_decisions.maxItems). The schema is now the same for any needs; the
    per-need binding is the server's (test_decisions_are_checked_against_the_needs_own_candidates).
    """
    import json

    from app.features.plan_generation.application.llm_functions import GROUNDED_REHAB_PLAN_SCHEMA

    schema = ro.author_schema_for_needs(GROUNDED_REHAB_PLAN_SCHEMA, BY_NEED)
    other = ro.author_schema_for_needs(GROUNDED_REHAB_PLAN_SCHEMA, [{"need_id": "z", "candidates": []}])
    assert json.dumps(schema, sort_keys=False) == json.dumps(other, sort_keys=False)
    assert "need_decisions" in schema["required"]
    item = schema["properties"]["need_decisions"]["items"]
    assert "enum" not in item["properties"]["need_id"] and "enum" not in item["properties"]["registry_id"]
    assert "need_decisions" not in GROUNDED_REHAB_PLAN_SCHEMA["properties"], "the legacy schema is unchanged"


def test_decisions_are_checked_against_the_needs_own_candidates():
    decisions, gaps, problems = ro.validate_need_decisions([
        {"need_id": "a", "decision": "REGISTRY", "registry_id": "R3", "reason": "x"},  # R3 was offered to b
        {"need_id": "b", "decision": "NO_INTERNAL_FIT", "registry_id": None, "reason": "none fits",
         "external_query": {"condition": "c", "intervention": "i", "search_condition": "c", "search_intervention": "i"}},
        {"need_id": "zz", "decision": "REGISTRY", "registry_id": "R1", "reason": "x"},
    ], BY_NEED)
    assert decisions == {"b": {"need_id": "b", "decision": "NO_INTERNAL_FIT", "registry_id": None, "reason": "none fits"}}
    assert [g["need_id"] for g in gaps] == ["b"]
    assert {(p["need_id"], p["problem"]) for p in problems} == {
        ("a", "registry_id_not_offered_for_need"), ("zz", "unknown_need")}


def test_no_internal_fit_without_a_searchable_query_is_named_not_searched():
    _, gaps, problems = ro.validate_need_decisions(
        [{"need_id": "b", "decision": "NO_INTERNAL_FIT", "registry_id": None, "reason": "r", "external_query": None}],
        BY_NEED,
    )
    assert gaps == []
    assert ("b", "no_internal_fit_without_query") in {(p["need_id"], p["problem"]) for p in problems}
    assert ("a", "undecided") in {(p["need_id"], p["problem"]) for p in problems}


def test_a_registry_exercise_must_name_a_need_that_offered_it():
    plan = _plan(
        {"exercise_id": "R1", "need_id": "a"},  # fine
        {"exercise_id": "R3", "need_id": "a"},  # offered for b, named under a
        {"exercise_id": "R1"},                  # names no need
        {"exercise_id": "R3", "need_id": "b"},  # b was declared NO_INTERNAL_FIT
        {"exercise_id": None, "evidence_pmids": ["1"]},  # not a registry exercise: not this rule
    )
    violations = ro.need_binding_violations(plan, BY_NEED, {"b": {"decision": "NO_INTERNAL_FIT"}})
    assert violations == {p: ro.REASON_NOT_OFFERED_FOR_NEED for p in (
        "phases.0.exercises.1", "phases.0.exercises.2", "phases.0.exercises.3")}


# ── never from memory ──────────────────────────────────────────────────────


def test_an_exercise_outside_the_registry_needs_a_retrieved_citation():
    plan = _plan(
        {"exercise_id": "R1"},                           # registry: no evidence needed
        {"exercise_id": None, "evidence_pmids": ["11"]},  # cited, retrieved
        {"exercise_id": None, "evidence_pmids": []},      # from memory
        {"exercise_id": None},                            # cited by a statement below
        {"exercise_id": None},                            # its statement cites nothing retrieved
        {"exercise_id": None},                            # its only support is derived structure
    )
    statements = [
        {"claim_path": "phases.0.exercises.3", "provenance": {"channel": "GENERAL_EVIDENCE", "pmid": "11"},
         "support_state": "SUPPORTED"},
        {"claim_path": "phases.0.exercises.4", "provenance": {"channel": "GENERAL_EVIDENCE", "pmid": "99"},
         "support_state": "SUPPORTED"},
        {"claim_path": "phases.0.exercises.5", "provenance": {"channel": "DERIVED_STRUCTURE"},
         "support_state": "SUPPORTED"},
    ]
    assert ro.uncited_authored_exercises(plan, statements, {"11"}) == [
        "phases.0.exercises.2", "phases.0.exercises.4", "phases.0.exercises.5"]


def test_admission_no_longer_counts_derived_structure_as_an_exercise():
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline

    pipe = CandidatePipeline.__new__(CandidatePipeline)
    kept, withheld, authored = pipe._admit_statements(
        [{"claim_path": "phases.0.exercises.0", "text": "from memory",
          "provenance": {"channel": "DERIVED_STRUCTURE"}, "support_state": "SUPPORTED"}],
        [], [], patient_fact_ids=set(),
    )
    assert kept == [] and authored == []
    assert withheld == [("phases.0.exercises.0", "EXERCISE_NOT_GROUNDED")]


def test_the_author_prompt_removes_the_memory_permission():
    from app.features.plan_generation.application.llm_functions import AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT as P

    assert "Author an exercise only when no offered row fits" not in P
    assert "Never write an exercise from memory." in P
    assert "registry_candidates_by_need" in P and "need_decisions" in P and "NO_INTERNAL_FIT" in P


# ── the retired gap continuation ──────────────────────────────────────────


def test_the_gap_continuation_has_no_code_left_to_send_it():
    """N1 (2026-10-09): the continuation was unreachable under the three-call
    contract, so its prompt, its schemas and its merge are gone at the root. An
    unmet need is withheld and disclosed (_fill_registry_gaps); an exercise
    outside the registry is kept only with a citation AUTHOR's own pack holds
    (uncited_authored_exercises, test_verified_external_exercise_fallback)."""
    from app.features.plan_generation.application import dispatch_budget, llm_functions

    for name in ("gap_evidence_queries", "gap_query_id", "gap_exercise_schema",
                 "gap_continuation_schema", "merge_gap_exercises", "remove_inserted"):
        assert not hasattr(ro, name), name
    assert not hasattr(llm_functions, "AUTHOR_GAP_CONTINUATION_PROMPT")
    assert not hasattr(dispatch_budget, "GAP_CONTINUATION_STAGE")
    assert GAP_CONTINUATION_STAGE not in dispatch_budget.GENERATION_STAGES
    assert GAP_CONTINUATION_STAGE not in dispatch_budget.LOGICAL_CALL_PREREQUISITE


def test_the_need_mismatch_reading_takes_the_last_verdict_per_path():
    verdicts = [
        {"claim_path": "phases.0.exercises.0", "verdict": "NOT_APPLICABLE", "reason_codes": ["NEED_MISMATCH"]},
        {"claim_path": "phases.0.exercises.1", "verdict": "NOT_APPLICABLE", "reason_codes": ["need_mismatch"]},
        {"claim_path": "phases.0.exercises.1", "verdict": "SUPPORTED", "reason_codes": []},
        {"claim_path": "statements.0", "verdict": "UNSUPPORTED", "reason_codes": ["NEED_MISMATCH"]},
    ]
    assert ro.need_mismatch_paths(verdicts) == {"phases.0.exercises.0"}


def test_the_verifier_is_asked_whether_each_exercise_fits_its_need():
    from app.features.plan_generation.application.llm_functions import VERIFY_COMPLETE_ARTIFACT_PROMPT as V

    assert "NEED_MISMATCH" in V and "shared_context.registry_needs" in V


# ── the physical cap: the three calls, nothing raises it ───────────────────


def test_the_cap_function():
    """THREE calls (owner 2026-10-09). Nothing raises the cap (the gap
    continuation's flag is gone), and a configured cap never exceeds three."""
    assert MAX_PHYSICAL_CALLS_PER_JOB == 3
    assert physical_call_cap(None) == 3
    assert physical_call_cap(5) == 3
    assert physical_call_cap(9) == 3
    assert physical_call_cap(2) == 2


@pytest.fixture
def _ledger(monkeypatch):
    from app.db.database import engine
    from app.features.plan_generation.infrastructure import job_repo
    from app.models.plan_generation_call import PlanGenerationCall

    create_tables(engine, [PlanGenerationCall.__table__])
    monkeypatch.setattr(job_repo, "claim_is_current", lambda db, **kw: True)
    token = call_ledger._CONTEXT.set(None)
    with ledgers_open_for_claimed_jobs(monkeypatch):
        yield
    call_ledger._CONTEXT.reset(token)


def _stage_req(stage):
    from tests.unit.test_g0_call_ledger import _req

    return replace(_req(), generation_stage=stage)


def test_the_durable_cap_is_the_three_calls_and_no_repair_round_exists(_ledger):
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from tests.unit.test_g0_call_ledger import _Provider

    inner = _Provider("ok")
    provider = RecordingLLMProvider(inner)
    spend_ledger.begin()
    call_ledger.begin("cap-gap-000000000000000000000000001", 1, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
    for stage in ("assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"):
        asyncio.run(provider.call_with_tool(_stage_req(stage)))
    for stage in ("repair_rejected_artifact_paths", "recheck_repaired_artifact_paths"):
        with pytest.raises(LogicalCallContractRefused):
            asyncio.run(provider.call_with_tool(_stage_req(stage)))
    with pytest.raises(PhysicalCallCapReached):
        asyncio.run(provider.call_with_tool(_stage_req("verify_complete_artifact")))
    assert inner.calls == 3


def test_no_gap_continuation_is_ever_dispatched(_ledger):
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from tests.unit.test_g0_call_ledger import _Provider, _rows

    inner = _Provider("ok")
    provider = RecordingLLMProvider(inner)
    job = "cap-gap-000000000000000000000000002"
    spend_ledger.begin()
    call_ledger.begin(job, 1, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
    for stage in ("assess_patient_context", "author_grounded_rehabilitation_plan"):
        asyncio.run(provider.call_with_tool(_stage_req(stage)))
    with pytest.raises(LogicalCallContractRefused):
        asyncio.run(provider.call_with_tool(_stage_req(GAP_CONTINUATION_STAGE)))
    asyncio.run(provider.call_with_tool(_stage_req("verify_complete_artifact")))
    assert physical_calls_available() == 0
    assert inner.calls == 3
    assert GAP_CONTINUATION_STAGE not in [r["stage"] for r in _rows(job)]


def test_a_continuation_without_a_completed_authoring_is_refused(_ledger):
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from tests.unit.test_g0_call_ledger import _Provider

    inner = _Provider("ok")
    provider = RecordingLLMProvider(inner)
    spend_ledger.begin()
    call_ledger.begin("cap-gap-000000000000000000000000003", 1, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
    with pytest.raises(LogicalCallContractRefused):
        asyncio.run(provider.call_with_tool(_stage_req(GAP_CONTINUATION_STAGE)))
    assert inner.calls == 0


def test_a_historical_gap_row_is_still_read_as_logical_call_two():
    """Jobs recorded before the three-call contract may hold a gap-continuation
    row. It is still owned by logical call 2 when read, and counted as the one
    extra physical request it was; a new job can never create one (above)."""
    from app.features.plan_generation.application.generation_condition import LOGICAL_CALL_2, STAGE_OWNER
    from app.features.plan_generation.application.poll_condition import poll_condition
    from app.features.plan_generation.infrastructure.call_recorder import LOGICAL_CALL

    assert STAGE_OWNER[GAP_CONTINUATION_STAGE] == LOGICAL_CALL_2
    # Its logical_call column was written when the row was; no new row is labelled.
    assert GAP_CONTINUATION_STAGE not in LOGICAL_CALL

    class _Ledger(list):
        read_available = True

    with_gap = ["assess_patient_context", "author_grounded_rehabilitation_plan", GAP_CONTINUATION_STAGE,
                "verify_complete_artifact"]
    ledger = _Ledger((i, s, None, None, None, "completed") for i, s in enumerate(with_gap))
    assert poll_condition(reserved_calls=4, ledger=ledger)["physical_call_limit"] == MAX_PHYSICAL_CALLS_PER_JOB + 1
    three = [s for s in with_gap if s != GAP_CONTINUATION_STAGE]
    ledger = _Ledger((i, s, None, None, None, "completed") for i, s in enumerate(three))
    view = poll_condition(reserved_calls=3, ledger=ledger)
    assert view["physical_call_limit"] == MAX_PHYSICAL_CALLS_PER_JOB and view["physical_budget"] == "within"


# ── retrieval wiring ───────────────────────────────────────────────────────


def test_a_legacy_assessment_keeps_the_lexical_pool():
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from tests.bench.fixtures import BenchExerciseRepo

    class Repo(BenchExerciseRepo):
        async def registry_by_need(self, **kwargs):
            raise AssertionError("no needs, no per-need retrieval")

    pipe = CandidatePipeline.__new__(CandidatePipeline)
    pipe._exercises, pipe._pool_limit = Repo(), 5
    from app.features.plan_generation.policy.execution_contract import ExecutionContract
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD

    pipe._execution = ExecutionContract.from_bundle(bundle_from_payload(BENCH_POLICY_PAYLOAD))
    pool = asyncio.run(pipe._registry_candidates({"registry_targeting": {"specialties": ["generic"]}}, "en"))
    assert len(pool) == 5 and not getattr(pool, "by_need", None)


def test_the_retrieval_is_checkpointed_and_replayed_without_a_second_search():
    from app.features.plan_generation.application.ports import RegistryExercise
    from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointExerciseRepo
    from tests.bench.fixtures import bench_pool

    class Store:
        def __init__(self):
            self.entries = {}

        async def read(self, key):
            return self.entries.get(key)

        async def write(self, key, value):
            self.entries[key] = value

    class Inner:
        calls = 0

        async def registry_by_need(self, **kwargs):
            Inner.calls += 1
            row = bench_pool(1)[0]
            return {"needs": [{"need_id": "a", "query": "q", "origin_ids": [], "candidates": [
                {"exercise_id": row.exercise_id, "rank": 1, "has_video": True}]}],
                "exercises": [row], "audit": {"vector_state": "searched"}}

    store = Store()
    repo = CheckpointExerciseRepo(Inner(), store)
    first = asyncio.run(repo.registry_by_need(needs=[{"need_id": "a", "query": "q"}], plan_language="en", top_k=5))
    second = asyncio.run(repo.registry_by_need(needs=[{"need_id": "a", "query": "q"}], plan_language="en", top_k=5))
    assert Inner.calls == 1
    assert all(k.startswith("registry:") for k in store.entries), "dropped on a doctor's retry like the pool (OM-6)"
    assert isinstance(second["exercises"][0], RegistryExercise) and second["needs"] == first["needs"]
    assert first["audit"]["checkpoint_replay"] is False and second["audit"]["checkpoint_replay"] is True


def test_a_provider_that_cannot_be_built_leaves_retrieval_lexical_only_and_says_so(monkeypatch):
    from app.features.plan_generation.infrastructure import embedding_provider
    from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo

    def refuse():
        raise embedding_provider.EmbeddingUnavailableError("no model configured")

    monkeypatch.setattr(embedding_provider, "build_embedding_provider", refuse)
    repo = SqlExerciseRepo(object())
    service, state = repo._registry_retrieval(5)
    assert state == "unavailable:EmbeddingUnavailableError"
    assert service._embedder is None and service._vectors is None
    assert repo._registry_retrieval(5)[0] is service, "built once per job"
