"""SPEC-SAFETY-DOMAINS: every safety domain Call 1 marks relevant is searched (B2B item 1).

Owner spec (2026-10-04): interactions, medication precautions, diet,
supplements, contraindications, adverse events, red flags / escalation, stop
criteria, monitoring, progression limits and return to activity "must come from
the external evidence layer whenever they are relevant to the case history".
Main 39ef600 searched only REQUIRED questions with need_state
CLINICAL_EVIDENCE_GAP (evidence_need_routing.py:80, :88-89, HX L-23), had no
slot for the domain at all (an evidence question with one was a schema failure),
and no server check that a relevant domain had a question.

Now: Call 1 answers `safety_domain_relevance` (one row per domain) and tags the
one question per relevant domain with `safety_domain`; the server searches it
whatever its status or need state, discloses a relevant domain without a
question, searches one question per domain, and records it all in
`safety_domain_audit`. Registry exercises never trigger retrieval.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.application.evidence_need_routing import route_needs
from app.features.plan_generation.application.safety_domains import (
    SAFETY_DOMAIN_QUESTION_MISSING,
    SAFETY_DOMAIN_QUESTIONS_MERGED,
    SAFETY_DOMAIN_RELEVANCE_NOT_STATED,
    SAFETY_DOMAINS,
    SAFETY_DOMAINS_NOT_ASSESSED,
    plan_safety_domains,
)
from app.features.plan_generation.policy.execution_contract import ExecutionContract

# The orchestrator harness (static registry, mocked PubMed transport, real recording leaf).
from tests.unit.test_orchestrator_registry_first_end_to_end import (  # noqa: F401 (autouse fixture)
    CASE,
    _hooks,
    _ledger_schema,
    _OrchestratorRepo,
    _PubMedTransport,
)


def _relevance(relevant: dict[str, bool]) -> list[dict]:
    return [
        {"safety_domain": d, "relevant": relevant.get(d, False), "origin_ids": ["case_history"],
         "reason": f"decided from the case for {d}"}
        for d in SAFETY_DOMAINS
    ]


def _q(query_id, domain=None, status="REQUIRED", state="CLINICAL_EVIDENCE_GAP", condition="stroke"):
    row = {"query_id": query_id, "condition": condition, "intervention": f"{query_id} evidence",
           "population": "", "rehabilitation_phase": "", "drugs": [], "domain": "x", "status": status,
           "reason": "r", "origin_ids": ["case_history"], "search_condition": condition,
           "search_intervention": "exercise", "need_state": state}
    if domain:
        row["safety_domain"] = domain
    return row


# ── the server's coverage check, as a unit ────────────────────────────────


def test_a_relevant_domain_is_searched_whatever_its_status_and_need_state():
    assessment = {"safety_domain_relevance": _relevance({"interactions": True})}
    queries = [_q("q-int", "interactions", status="SUPPLEMENTARY", state="SUPPORTED")]
    searched, findings, audit = plan_safety_domains(assessment, queries)
    assert searched == {"q-int": "interactions"}
    routed, records, _ = route_needs(queries, always_search=frozenset(searched))
    assert [q["query_id"] for q in routed] == ["q-int"]
    assert records[0]["external_search"] is True and records[0]["safety_domain"] == "interactions"
    # Without the safety slot the same SUPPLEMENTARY / SUPPORTED question is not searched (HX L-23 kept).
    routed, records, _ = route_needs(queries)
    assert routed == [] and records[0]["external_search"] is False
    assert next(r for r in audit if r["safety_domain"] == "interactions")["state"] == "searched"


def test_a_relevant_domain_without_a_question_is_a_doctor_attention_finding():
    assessment = {"safety_domain_relevance": _relevance({"monitoring": True, "stop_criteria": True})}
    searched, findings, audit = plan_safety_domains(assessment, [_q("q-stop", "stop_criteria")])
    assert searched == {"q-stop": "stop_criteria"}
    (missing,) = [f for f in findings if f["kind"] == SAFETY_DOMAIN_QUESTION_MISSING]
    assert missing["outcome"] == "DOCTOR_ATTENTION" and missing["paths"] == ["monitoring"]
    assert next(r for r in audit if r["safety_domain"] == "monitoring")["state"] == "question_missing"


def test_one_question_per_domain_is_searched_and_the_rest_disclosed():
    assessment = {"safety_domain_relevance": _relevance({"adverse_events": True})}
    queries = [_q("q-a1", "adverse_events", status="SUPPLEMENTARY"), _q("q-a2", "adverse_events"),
               _q("q-a3", "adverse_events")]
    searched, findings, audit = plan_safety_domains(assessment, queries)
    assert searched == {"q-a2": "adverse_events"}, "the REQUIRED one is preferred"
    (merged,) = [f for f in findings if f["kind"] == SAFETY_DOMAIN_QUESTIONS_MERGED]
    assert merged["paths"] == ["q-a1", "q-a3"]


def test_unanswered_domains_and_a_missing_answer_are_never_silent():
    rows = _relevance({})[:3]
    _, findings, _ = plan_safety_domains({"safety_domain_relevance": rows}, [])
    (row,) = [f for f in findings if f["kind"] == SAFETY_DOMAIN_RELEVANCE_NOT_STATED]
    assert row["paths"] == list(SAFETY_DOMAINS[3:])
    _, findings, audit = plan_safety_domains({}, [])
    assert [f["kind"] for f in findings] == [SAFETY_DOMAINS_NOT_ASSESSED]
    assert {r["state"] for r in audit} == {"not_assessed"}


def test_a_question_for_a_domain_marked_not_relevant_is_an_ordinary_question():
    assessment = {"safety_domain_relevance": _relevance({})}
    searched, findings, audit = plan_safety_domains(assessment, [_q("q-diet", "diet", status="SUPPLEMENTARY")])
    assert searched == {} and findings == []
    assert next(r for r in audit if r["safety_domain"] == "diet")["state"] == (
        "not_relevant_question_routed_as_ordinary"
    )


# ── end to end through the pipeline, required-only typed policy ───────────


def _run(job: str, relevant: dict[str, bool], questions: list[dict]):
    from app.features.plan_generation.application import call_ledger, spend_ledger
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.dispatch_budget import MAX_PHYSICAL_CALLS_PER_JOB
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.schema_double import SchemaDrivenProvider

    hooks, state = _hooks(gap=False)
    base_assess = hooks["assess_patient_context"]

    def assess(req, value):
        value = base_assess(req, value)
        for query in value["evidence_queries"]:
            query["need_state"] = "SUPPORTED"  # an ordinary question: not searched under required-only
            query["origin_ids"] = ["case_history"]
        value["evidence_queries"] += questions
        value["safety_domain_relevance"] = _relevance(relevant)
        return value

    hooks["assess_patient_context"] = assess
    provider = SchemaDrivenProvider(hooks=hooks)
    pipeline = CandidatePipeline(
        llm=RecordingLLMProvider(provider), evidence_retriever=PubMedEvidenceRetriever(),
        exercise_repo=_OrchestratorRepo(), policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    pipeline._execution = ExecutionContract(minimum_evidence=True, explicit_need_states=True)
    spend_ledger.begin()
    # job ids are String(36) (plan_generation_jobs.id, plan_generation_calls.job_id): 15 + 21.
    call_ledger.begin(f"safety-domains-{job:0>21}", 1, physical_call_cap=MAX_PHYSICAL_CALLS_PER_JOB)
    return asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["case_history"]))


def test_the_pipeline_searches_each_relevant_domain_and_discloses_the_uncovered_one():
    questions = [
        _q("q-int", "interactions", status="SUPPLEMENTARY", state="SUPPORTED", condition="knee arthroplasty"),
        _q("q-stop", "stop_criteria", condition="knee arthroplasty"),
    ]
    outcome = _run("e2e", {"interactions": True, "stop_criteria": True, "monitoring": True}, questions)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    retrieved = {
        row["query_id"] for row in outcome.evidence_query_audit if row.get("kind") == "retrieval_summary"
    }
    # Both relevant domains were searched; the SUPPLEMENTARY / SUPPORTED one as well.
    # REWRITTEN (E4, EXT): this pinned that the exercise needs never reach the
    # literature when Call 1 writes no conditional question for them - the root
    # of staging hip 092c21f0 (chair_transfer: NO_INTERNAL_FIT after 0 external
    # searches). Each exercise need's conditional question is now derived by the
    # server and searched before Author (gap:<need_id>).
    # REWRITTEN 2026-10-13 (owner platform specification + retrieval contract, superseding R-B1's
    # "candidates offered -> no gap question"): every exercise need holds its question before Author.
    assert retrieved == {"q-int", "q-stop", "gap:n-sts", "gap:n-water"}, retrieved
    # SPEC-SOURCES: the interaction question searched every publication type, stop criteria the default.
    scopes = {row["query_id"]: row["publication_scope"] for row in outcome.evidence_query_audit
              if row.get("kind") == "retrieval_summary"}
    assert scopes == {"q-int": "all_publication_types", "q-stop": "systematic_recent",
                      "gap:n-sts": "systematic_recent", "gap:n-water": "systematic_recent"}
    assert _PubMedTransport.searches, "the mocked transport answered"
    # The ordinary SUPPORTED question never reached the literature.
    assert "q-exercise" not in retrieved
    assert any("sit to stand" in i for _, i in _PubMedTransport.searches)
    missing = [f for f in outcome.findings if f.get("kind") == SAFETY_DOMAIN_QUESTION_MISSING]
    assert missing and missing[0]["paths"] == ["monitoring"]
    audit = {row["safety_domain"]: row for row in outcome.artifact["safety_domain_audit"]}
    assert audit["interactions"]["searched"] and audit["stop_criteria"]["searched"]
    assert audit["monitoring"]["state"] == "question_missing"
    assert audit["diet"]["state"] == "not_relevant"


def test_with_no_relevant_domain_a_registry_only_case_searches_nothing():
    """REWRITTEN (E4, EXT): "searches nothing" pinned that an exercise need is never
    searched externally unless Call 1 wrote its conditional question (staging hip
    092c21f0). With no relevant safety domain, the only searches are the two
    exercise needs' conditional questions, derived by the server before Author.

    REWRITTEN 2026-10-13 (owner platform specification + retrieval contract, superseding R-B1):
    candidates offered are not suitability, so both exercise needs keep their evidence question."""
    outcome = _run("registry-only", {}, [])
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    assert sorted(i for _, i in _PubMedTransport.searches) == ["(aquatic exercise)", "(sit to stand from chair)"]
    assert not [f for f in outcome.findings if str(f.get("kind", "")).startswith("safety_domain")]
