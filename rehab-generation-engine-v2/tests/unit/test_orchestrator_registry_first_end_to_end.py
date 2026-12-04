"""The owner's orchestrator, end to end, offline (SPEC-ORCHESTRATOR, 2026-10-05).

"External LLM is orchestrator. It shouldn't retrieve all exercises to the
condition; it should select first from the full internal repo (exercises,
4-language instructions, videos); if not found it will retrieve externally."

The full new path with no network and no cost:

    Call 1   retrieval_needs (the model decides what to search)
    server   hybrid retrieval over a static registry row source with fixture
             vectors (RegistryRetrievalService + retrieve_registry_by_need)
    server   conditional queries from Assess through the real PubMed retriever
             over a mocked transport, after internal lookup and before Author
    Call 2   registry_candidates_by_need -> need_decisions, one NO_INTERNAL_FIT;
             author supported external exercise from supplied evidence
    Call 3   verify the artifact, with no continuation, repair or recheck

Every provider request goes through the real recording leaf
(RecordingLLMProvider) inside a job ledger opened with the production cap,
so the durable count proves: 3 physical calls with or without a gap, an
uncited authored exercise withheld, an unoffered id
withheld.
"""

from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.dispatch_budget import MAX_PHYSICAL_CALLS_PER_JOB
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.embedding_provider import FixtureEmbeddingProvider
from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever
from app.features.plan_generation.infrastructure.registry_retrieval import (
    RegistryRetrievalService,
    retrieve_registry_by_need,
)
from app.features.plan_generation.infrastructure.registry_search_document import (
    PLAN_LANGUAGES,
    RegistrySearchRow,
    StaticRegistryRowSource,
    content_sha256,
    search_document,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests._reference_rows import ledgers_open_for_claimed_jobs
from tests.fixture_schema import create_tables

CASE = "68-year-old woman, five days after right total knee arthroplasty, walking with a frame."
# Test data for a static registry: names the lexical arm can find. Not engine code.
NAMES = ("Sit to stand from chair", "Heel raises standing", "Seated knee extension",
         "Step ups", "Ankle pumps", "Quadriceps setting")
GAP_PMID = "41000001"


# ── a static registry, searched through the real retrieval service ─────────


def _registry():
    rows = [replace(row, canonical_name=name, display_name_en=name) for row, name in zip(bench_pool(len(NAMES)), NAMES)]
    search_rows = [
        RegistrySearchRow(
            exercise_id=row.exercise_id,
            canonical_name=row.canonical_name,
            names={"en": row.canonical_name, "ru": row.display_name_ru, "uz-Latn": row.display_name_uz_latn,
                   "uz-Cyrl": row.display_name_uz_cyrl},
            instruction_en=row.instructions["en"],
            instruction_languages=frozenset(PLAN_LANGUAGES),
            has_verified_video=row.has_verified_video,
        )
        for row in rows
    ]
    return rows, search_rows


class _Vectors:
    def __init__(self, model, vectors, rows=()):
        self.model, self._vectors = model, vectors
        self._hashes = {r.exercise_id: content_sha256(r) for r in rows}

    def vectors(self, *, model, version):
        return dict(self._vectors) if model == self.model else {}

    def stored_hashes(self, *, model, version):
        return dict(self._hashes) if model == self.model else {}


class _FixtureEmbedder:
    """Deterministic local vectors (hashed words): plumbing, not semantics."""

    def __init__(self):
        self._inner = FixtureEmbeddingProvider()
        self.model = self._inner.model
        self.embedded: list[list[str]] = []

    async def embed(self, texts, *, purpose):
        self.embedded.append(list(texts))
        return [self._inner.vector(t) for t in texts]


class _OrchestratorRepo(BenchExerciseRepo):
    def __init__(self):
        rows, search_rows = _registry()
        super().__init__(pool=rows)
        self.embedder = _FixtureEmbedder()
        vectors = {r.exercise_id: self.embedder._inner.vector(search_document(r)) for r in search_rows}

        async def run_sync(fn):
            return fn()

        self.service = RegistryRetrievalService(
            rows=StaticRegistryRowSource(search_rows), vectors=_Vectors(self.embedder.model, vectors, search_rows),
            embedder=self.embedder, top_k=3, run_sync=run_sync,
        )
        self.searched: list[list[dict]] = []

    async def pool_for(self, **kwargs):  # the legacy pool must not be read on the new path
        raise AssertionError("pool_for read although Call 1 named retrieval needs")

    async def registry_by_need(self, *, needs, plan_language, top_k, condition_keywords=()):
        self.searched.append(list(needs))
        by_id = {row.exercise_id: row for row in self.pool}

        async def load_rows(ids):
            return {i: by_id[i] for i in ids if i in by_id}

        return await retrieve_registry_by_need(self.service, needs, plan_language=plan_language, load_rows=load_rows,
                                               condition_keywords=condition_keywords)


# ── PubMed behind a mocked transport ───────────────────────────────────────


class _PubMedTransport:
    """Stands in for app.services.rehab.pubmed_service.PubMedService: the network edge."""

    searches: list[tuple[str, str]] = []

    async def search(self, condition, intervention, **kwargs):
        type(self).searches.append((condition, intervention))
        gap = "aquatic" in f"{condition} {intervention}".lower()
        pmid = GAP_PMID if gap else str(42000000 + len(type(self).searches))
        article = SimpleNamespace(
            pmid=pmid, url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", title=f"trial {pmid}",
            abstract="Supervised exercise improved function in adults in this randomised trial.",
            journal="J", year="2024", is_systematic_review=False, is_rct=True, is_meta_analysis=False,
            is_guideline=False, publication_types=("Randomized Controlled Trial",), suppressed=False,
            decay_status="current",
        )
        return [article], SimpleNamespace(source="pubmed_live", full_query_string=f"{condition} {intervention}",
                                          pmids_returned=[pmid], pmids_final=[pmid])


# ── the model's answers (a fixture provider with hooks) ────────────────────


def _hooks(*, gap: bool, uncited_gap: bool = False, extras: bool = False, mismatch: bool = False,
           partial: bool = False, omit_decision: bool = False):
    state: dict[str, Any] = {}

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        source = value["facts"][0]["source_id"]
        value["retrieval_needs"] = [
            {"need_id": "n-sts", "query": "sit to stand from chair", "origin_ids": [source]},
            {"need_id": "n-water", "query": "aquatic exercise", "origin_ids": [source]},
        ]
        for query in value["evidence_queries"]:
            query["safety_question"] = False
        if gap:
            query = copy.deepcopy(value["evidence_queries"][0])
            query.update(query_id="gap:n-water", intervention="aquatic exercise",
                         search_intervention="aquatic exercise", status="REQUIRED")
            value["evidence_queries"].append(query)
        return value

    def author(req, value):
        value = candidate_hooks.author(req, value)
        payload = json.loads(req.user_message)
        state["author_payload"] = payload
        catalogue = {row["registry_id"]: row for row in payload["registry_candidates"]}
        needs = {n["need_id"]: n for n in payload["registry_candidates_by_need"]}
        state["offered"] = {k: [c["registry_id"] for c in n["candidates"]] for k, n in needs.items()}
        for need in needs.values():
            for reference in need["candidates"]:
                # REG-1: a reference may state the row's recorded condition fit.
                assert set(reference) - {"condition_fit"} == {"registry_id", "rank"}
                assert reference.get("condition_fit", "applicable") in {"applicable", "not_recorded", "other_conditions"}
                row = {**catalogue[reference["registry_id"]], "rank": reference["rank"]}
                assert {"rank", "instructions"} <= set(row), row
                assert "has_video" not in row, "media availability must not reach clinical selection"
                assert not {"rrf_score", "vector_cosine", "lexical_share"} & set(row), "no scores to Call 2"
        sts = state["offered"]["n-sts"][0]
        water = state["offered"]["n-water"]
        ids = [sts] + ([] if gap and not partial else [water[0]])
        if extras:
            # an id offered for n-water named under n-sts; an id never offered; an exercise from memory
            other = next(i for i in water if i not in state["offered"]["n-sts"])
            ids += [other, "NOT-OFFERED-9999", None]
        plan = candidate_hooks.delivered_plan(ids)
        exercises = plan["phases"][0]["exercises"]
        exercises[0]["need_id"] = "n-sts"
        if not gap or partial:
            exercises[1]["need_id"] = "n-water"
        if extras:
            exercises[-3]["need_id"] = "n-sts"
            exercises[-2]["need_id"] = "n-sts"
            exercises[-1].pop("evidence_pmids", None)
        value["plan"] = plan
        value["statements"] = [s for s in value["statements"] if not s["claim_path"].startswith("phases.")] + (
            candidate_hooks.statements_for_plan_exercises(candidate_hooks._supplied_ids(req)[0], 1, len(exercises))
        )
        value["need_decisions"] = [
            {"need_id": "n-sts", "decision": "REGISTRY", "registry_id": sts, "reason": "fits", "external_query": None},
            {"need_id": "n-water", "decision": "PARTIAL_INTERNAL_FIT" if partial else "NO_INTERNAL_FIT",
             "registry_id": water[0] if partial else None,
             "reason": "no offered candidate is done in water",
             "external_query": {"condition": "knee arthroplasty", "intervention": "aquatic exercise",
                                "search_condition": "knee arthroplasty", "search_intervention": "aquatic exercise"}}
            if gap else
            {"need_id": "n-water", "decision": "REGISTRY", "registry_id": water[0], "reason": "fits",
             "external_query": None},
        ]
        if omit_decision:
            value["need_decisions"] = value["need_decisions"][:1]
        if extras:
            value["need_decisions"].append(
                {"need_id": "n-sts", "decision": "REGISTRY", "registry_id": "NOT-OFFERED-9999", "reason": "x",
                 "external_query": None})
        state["template"] = copy.deepcopy(exercises[0])
        if gap:
            # Same Author call consumes the conditional evidence retrieved
            # after registry lookup, before this request. No continuation.
            assert GAP_PMID in req.user_message
            exercise = {k: copy.deepcopy(v) for k, v in state["template"].items()
                        if k not in ("exercise_id", "need_id", "evidence_pmids")}
            exercise.update(name="Water walking", exercise_id=None, need_id="n-water",
                            evidence_pmids=[] if uncited_gap else [GAP_PMID],
                            registry_gap_reason="No offered aquatic task")
            exercises.append(exercise)
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        if req.generation_stage == "verify_complete_artifact":
            state.setdefault("verify_shared", json.loads(req.user_message)["shared_context"])
            for row in value["verdicts"]:
                if row["claim_path"].startswith("statements."):
                    row.update(verdict="UNSUPPORTED", repairable=True, reason_codes=["X"],
                               support_in_context=True, repair_instruction="cite the fact")
                    break
            if mismatch:
                for row in value["verdicts"]:
                    if row["claim_path"] == "phases.0.exercises.0":
                        row.update(verdict="NOT_APPLICABLE", repairable=False, reason_codes=["NEED_MISMATCH"])
        return value

    def repair(req, value):
        value = candidate_hooks.repair(req, value)
        value["patches"] = [{"claim_path": c["claim_path"], "action": "REPLACE", "text": "corrected",
                             "provenance": c.get("provenance"), "preserved_reason_codes": ["X"]}
                            for c in json.loads(req.user_message)["claims"]]
        return value

    hooks = {**candidate_hooks.HOOKS, "assess_patient_context": assess,
             "author_grounded_rehabilitation_plan": author,
             "verify_complete_artifact": verify, "repair_rejected_artifact_paths": repair}
    return hooks, state


# ── the run, through the real recording leaf under the production cap ─────


@pytest.fixture(autouse=True)
def _ledger_schema(monkeypatch):
    from app.db.database import engine
    from app.features.plan_generation.infrastructure import job_repo
    from app.models.plan_generation_call import PlanGenerationCall

    create_tables(engine, [PlanGenerationCall.__table__])
    monkeypatch.setattr(job_repo, "claim_is_current", lambda db, **kw: True)
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", _PubMedTransport)
    _PubMedTransport.searches = []
    token = call_ledger._CONTEXT.set(None)
    with ledgers_open_for_claimed_jobs(monkeypatch):
        yield
    call_ledger._CONTEXT.reset(token)


def _run(job: str, **flags):
    from tests.unit.test_g0_call_ledger import _rows

    hooks, state = _hooks(**flags)
    provider = SchemaDrivenProvider(hooks=hooks)
    repo = _OrchestratorRepo()
    pipeline = CandidatePipeline(
        llm=RecordingLLMProvider(provider), evidence_retriever=PubMedEvidenceRetriever(), exercise_repo=repo,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    job_id = f"orch-{job:0>31}"
    spend_ledger.begin()
    call_ledger.begin(job_id, 1, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["case_history"]))
    return outcome, provider, repo, state, _rows(job_id)


def _stages(provider):
    return [call.stage for call in provider.calls]


def test_with_a_gap_three_physical_calls_and_three_logical_calls():
    outcome, provider, repo, state, rows = _run("gap", gap=True)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    assert _stages(provider) == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact",
    ]
    assert len(rows) == 3, "the durable ledger records exactly Assess, Author and Verify"
    assert outcome.logical_stages == (
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact",
    )
    # The model decides needs; a maintained name leads its need and, since FIT-1
    # (staging hip chair_transfer collapsed to one row), is also ranked by meaning
    # so alternatives fill the offer.
    assert [n["need_id"] for n in repo.searched[0]] == ["n-sts", "n-water"]
    assert len(repo.embedder.embedded) == 1 and repo.embedder.embedded[0][-1] == "aquatic exercise"
    assert len(repo.embedder.embedded[0]) == 2
    assert [n["lookup_route"] for n in outcome.registry_targeting["retrieval"]["per_need"]] == [
        "exact_maintained_identity", "semantic"
    ]
    assert outcome.registry_targeting["retrieval"]["vector_state"] == "searched"
    assert outcome.registry_offered < len(NAMES) * 2
    # Exactly the author's external query went out, for the gap only; AUTHOR saw its evidence in its one call.
    assert ("knee arthroplasty", "(aquatic exercise)") in _PubMedTransport.searches
    assert GAP_PMID in json.dumps(state["author_payload"])
    # The gap exercise is in the plan, cited to the retrieved PMID, no registry identity.
    authored = [e for e in outcome.artifact["plan"]["phases"][0]["exercises"] if e["name"] == "Water walking"]
    assert authored and authored[0]["exercise_id"] is None and authored[0]["evidence_pmids"] == [GAP_PMID]
    assert authored[0]["origin"] == "ai_suggested"
    # The registry exercise is bound to its need and needed no evidence.
    bound = outcome.artifact["plan"]["phases"][0]["exercises"][0]
    assert bound["exercise_id"] == state["offered"]["n-sts"][0] and not bound.get("evidence_pmids")
    assert state["verify_shared"]["registry_needs"] == [
        {"need_id": "n-sts", "query": "sit to stand from chair", "origin_ids": ["case_history"]},
        {"need_id": "n-water", "query": "aquatic exercise", "origin_ids": ["case_history"]},
    ]


def test_without_a_gap_three_physical_calls_and_no_external_exercise_search():
    """REWRITTEN (E4, EXT). This pinned "Call 1 wrote no gap question -> no external
    exercise search", the root of staging hip 092c21f0 (chair_transfer closed
    NO_INTERNAL_FIT after 0 external searches, the doctor told no source
    supported it). The server now derives each exercise need's conditional
    question from Call 1's own need query and condition and searches it BEFORE
    Author; still three physical calls, and the author still chooses the
    registry rows."""
    outcome, provider, repo, state, rows = _run("nogap", gap=False)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    assert _stages(provider) == [
        "assess_patient_context", "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ]
    assert len(rows) == 3
    assert outcome.logical_stages == (
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact",
    )
    # REWRITTEN 2026-10-13 (owner platform specification and retrieval contract; R-B1's
    # "candidates offered -> no external search" left needs whose offered rows were all unfit with
    # no evidence, live dcc2b56 jobs 2363662f/b984cbc4). Both needs were offered registry
    # candidates AND each still has its targeted evidence question searched before Author; the
    # author still chooses the registry rows (repository first in the decision).
    assert any("aquatic" in f"{c} {i}" for c, i in _PubMedTransport.searches)
    water = next(r for r in outcome.registry_targeting["conditional_evidence"] if r["need_id"] == "n-water")
    assert water["source"] == "server_derived" and water["query_id"] == "gap:n-water"
    assert water["registry_candidates"] > 0
    assert outcome.registry_targeting["need_decisions"] == [
        {"need_id": "n-sts", "decision": "REGISTRY", "registry_id": state["offered"]["n-sts"][0]},
        {"need_id": "n-water", "decision": "REGISTRY", "registry_id": state["offered"]["n-water"][0]},
    ]


def test_an_uncited_gap_exercise_is_withheld_by_the_server():
    """REWRITTEN (E4, EXT): the reason was pinned to the constant
    `no_supported_external_exercise`, which staging hip 092c21f0 showed for a
    need never searched. The reason is now the search receipt: here evidence was
    retrieved and the author's exercise cited none of it."""
    outcome, provider, repo, state, rows = _run("uncitedgap", gap=True, uncited_gap=True)
    assert outcome.artifact is not None
    names = [e["name"] for e in outcome.artifact["plan"]["phases"][0]["exercises"]]
    assert "Water walking" not in names
    finding = next(f for f in outcome.findings if f.get("kind") == "registry_gap_exercise_withheld")
    assert finding["outcome"] == "DOCTOR_ATTENTION" and "n-water:external_evidence_did_not_support" in finding["detail"]
    assert finding["reason"] == "external_evidence_did_not_support"
    assert "registry:AUTHORED_EXERCISE_UNCITED" in outcome.withheld_reasons.values()
    assert len(rows) == 3, "the uncited Author answer was withheld without another paid call"


def test_unoffered_ids_and_an_exercise_from_memory_are_withheld_and_the_plan_is_delivered():
    outcome, provider, repo, state, rows = _run("extras", gap=True, extras=True)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    reasons = outcome.withheld_reasons
    assert reasons["phases.0.exercises.1"] == "registry:EXERCISE_NOT_OFFERED_FOR_NEED"
    assert reasons["phases.0.exercises.2"] == "registry:UNOFFERED_EXERCISE_ID"
    assert reasons["phases.0.exercises.3"] == "registry:AUTHORED_EXERCISE_UNCITED"
    kinds = {f.get("kind") for f in outcome.findings}
    assert {"registry_exercise_need_unbound_withheld", "unoffered_registry_exercise_withheld",
            "authored_exercise_uncited_withheld", "registry_need_decision_invalid"} <= kinds
    delivered = {e.get("exercise_id") for e in outcome.artifact["plan"]["phases"][0]["exercises"]}
    assert "NOT-OFFERED-9999" not in delivered
    assert len(rows) == 3 and len(outcome.logical_stages) == 3


def test_a_verifier_need_mismatch_withholds_the_registry_exercise():
    outcome, provider, repo, state, rows = _run("mismatch", gap=False, mismatch=True)
    assert outcome.artifact is not None
    assert outcome.withheld_reasons.get("phases.0.exercises.0") == "registry:NEED_MISMATCH"
    assert "phases.0.exercises.0" not in (outcome.artifact.get("exercise_drafts") or {})
    finding = next(f for f in outcome.findings if f.get("kind") == "registry_exercise_need_mismatch_withheld")
    assert finding["outcome"] == "DOCTOR_ATTENTION"
    assert state["offered"]["n-sts"][0] not in {
        e.get("exercise_id") for e in outcome.artifact["plan"]["phases"][0]["exercises"]
    }


def test_partial_fit_keeps_the_registry_role_and_uses_pre_author_evidence():
    outcome, provider, repo, state, rows = _run("partial", gap=True, partial=True)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    decisions = outcome.registry_targeting["need_decisions"]
    partial = next(r for r in decisions if r["need_id"] == "n-water")
    assert partial["decision"] == "PARTIAL_INTERNAL_FIT"
    delivered = outcome.artifact["plan"]["phases"][0]["exercises"]
    assert any(e.get("exercise_id") == state["offered"]["n-water"][0] for e in delivered)
    assert any(e.get("name") == "Water walking" and e.get("evidence_pmids") == [GAP_PMID] for e in delivered)
    assert _stages(provider).count("author_gap_continuation") == 0
    assert len(rows) == 3


def test_an_unanswered_need_is_a_review_gap_even_when_another_need_has_a_registry_fit():
    outcome, provider, repo, state, rows = _run("missingdecision", gap=False, omit_decision=True)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    found = next(f for f in outcome.findings if f.get("kind") == "registry_need_decision_invalid")
    assert found["paths"] == ["need_decisions.n-water"]
    assert found["outcome"] == "DOCTOR_ATTENTION"
    assert outcome.artifact["requires_verification_findings_review"] is True


def test_gap_asset_discovery_is_connected_and_receipts_bind_final_exercise(monkeypatch):
    from app.features.plan_generation.application.registry_assets import AssetLookup
    from app.features.plan_generation.application.pipeline.plan_body import artifact_signature
    requests_seen = []
    async def lookup_assets(self, requests):
        requests_seen.extend(requests)
        return [AssetLookup(r.request_id, 'NOT_FOUND', 'public_asset_sources') for r in requests]
    monkeypatch.setattr(_OrchestratorRepo, 'lookup_assets', lookup_assets, raising=False)
    outcome, provider, repo, state, rows = _run('assetgap', gap=True)
    missing = [r for r in requests_seen if not r.registry_id]
    assert {r.asset_type for r in missing} == {'exercise', 'video'}
    assert all(r.query == 'aquatic exercise' for r in missing)
    receipts = [r for r in outcome.artifact['asset_retrieval'] if not r['registry_id']]
    assert receipts and all(r['delivered_paths'] for r in receipts)
    assert outcome.artifact['artifact_signature'] == artifact_signature(outcome.artifact)
    assert len(rows) == 3  # discovery buys no new model call
