"""Failed retrieval and a real zero-hit search have distinct, disclosed states.

An outage is the question's external-evidence gap (owner order 2026-10-09);
a search that answered nothing is a required-evidence coverage gap. Neither is
presented as supported, and neither is ever read as the other."""
from __future__ import annotations

from app.features.plan_generation.infrastructure.evidence_retriever import (
    record_call_audit,
)


def _record_like_production(store, row):
    """Record the way `PubMedEvidenceRetriever._record_query_audit` does:
    into the retriever's own list AND into the retrieval being captured."""
    store.append(row)
    record_call_audit(row)



import asyncio

import pytest

from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointEvidenceRetriever
from app.features.plan_generation.infrastructure.evidence_retriever import EvidenceUnavailable
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint
from tests.unit.test_candidate_three_stage_pipeline import _pipeline, CASE


@pytest.mark.asyncio
@pytest.mark.parametrize("outage", [True, False])
async def test_an_outage_and_zero_hits_are_distinct_disclosed_gaps(outage):
    class Retriever:
        query_audit = []

        async def retrieve(self, query):
            _record_like_production(self.query_audit, {"kind": "retrieval_summary", "query_id": query.query_id,
                                     "outcome": "failed" if outage else "empty"})
            if outage:
                raise EvidenceUnavailable("evidence sources unavailable")
            return []

    provider = SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS))
    pipeline = _pipeline(provider)
    store = MemoryCheckpoint()
    pipeline._evidence = CheckpointEvidenceRetriever(Retriever(), store)
    outcome = await pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    if outage:
        # Owner order 2026-10-09: the outage is each question's explicit,
        # disclosed GAP, never a stopped plan and never zero hits.
        assert outcome.disposition == "PROCEED", outcome.findings
        assert len(provider.calls) == 3
        audit = outcome.artifact["evidence_query_audit"]
        summaries = [row for row in audit if row.get("kind") == "retrieval_summary"]
        assert summaries and {row["outcome"] for row in summaries} == {"failed"}
        gap_rows = [row for row in audit if row.get("kind") == "evidence_source_gap"]
        assert sorted(row["query_id"] for row in gap_rows) == sorted(row["query_id"] for row in summaries)
        assert {row["reason"] for row in gap_rows} == {"source_unavailable"}
        assert not any(f["kind"] == "required_evidence_coverage_gap" for f in outcome.findings)
        found = [f for f in outcome.findings if f["kind"] == "external_evidence_gap"]
        assert len(found) == len(gap_rows) and {f["outcome"] for f in found} == {"DOCTOR_ATTENTION"}
        assert outcome.artifact["requires_verification_findings_review"] is True
        # The checkpoint keeps the GAP as the question's answer, never zero hits:
        # a resumed attempt replays the identical gap, not "nothing exists".
        frozen = [entry for entry in store.entries.values() if isinstance(entry, dict) and "articles" in entry]
        assert len(frozen) == len(gap_rows)
        for entry in frozen:
            assert entry["articles"] == []
            assert [row["kind"] for row in entry["audit"]] == ["evidence_source_gap"]
        generated = to_generation_outcome(outcome, "en")
        assert {gap.finding_code for gap in generated.plan.evidence_gaps} == {"EXTERNAL_EVIDENCE_GAP"}
        assert all(gap.finding_id for gap in generated.plan.evidence_gaps)
    else:
        # EV-4: a search that completed and found nothing is an evidence GAP.
        # The plan is still authored from what is supported and verified; the
        # gap is disclosed per question and approval waits on a Doctor decision.
        assert outcome.disposition == "PROCEED", outcome.findings
        assert outcome.logical_stages == (
            "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact")
        gap = next(f for f in outcome.findings if f["kind"] == "required_evidence_coverage_gap")
        assert gap["outcome"] == "DOCTOR_ATTENTION" and gap["paths"]
        assert "no retrieved source" not in gap["detail"]
        assert outcome.artifact["requires_verification_findings_review"] is True
        assert not any(f.get("outcome") == "STOP" for f in outcome.findings)


class _NoHits:
    query_audit: list = []

    async def retrieve(self, query):
        return []


def _empty_pack_run(hooks, *, max_queries=8):
    provider = SchemaDrivenProvider(hooks=hooks)
    pipeline = _pipeline(provider)
    pipeline._evidence = _NoHits()
    pipeline._max_evidence_queries = max_queries
    return asyncio.run(
        pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    )


def _technical_code_and_message(outcome):
    """NEVER-FAIL d10: the run is delivered as a doctor draft naming the evidence
    gap; the stop's own code and operator message stay on its record."""
    from app.features.plan_generation.application import doctor_draft
    from tests.never_fail_support import assert_delivered_as_draft

    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.EVIDENCE_UNAVAILABLE)
    # The per-question gaps the run disclosed reach the doctor beside the cause.
    codes = [finding.code for finding in generated.plan.findings]
    assert codes[0] == doctor_draft.EVIDENCE_UNAVAILABLE
    return outcome.artifact["draft"]["technical_code"], outcome.technical_failure["message"]


def _second_required_question(req, value):
    value = candidate_hooks.assess(req, value)
    first = value["evidence_queries"][0]
    value["evidence_queries"].insert(
        1,
        {
            **first,
            "query_id": "q-balance",
            "intervention": "balance training",
            "search_intervention": "balance training",
        },
    )
    return value


def test_a_required_question_the_cap_left_unasked_is_not_reported_as_searched():
    """C1-1: a REQUIRED question dropped by the search cap was never searched.
    It is its own disclosed gap, never "no retrieved source", and never a stop."""
    outcome = _empty_pack_run(
        {**candidate_hooks.HOOKS, "assess_patient_context": _second_required_question},
        max_queries=1,
    )
    assert outcome.disposition == "PROCEED", outcome.findings
    unasked = next(f for f in outcome.findings if f["kind"] == "required_evidence_not_searched")
    searched = next(f for f in outcome.findings if f["kind"] == "required_evidence_coverage_gap")
    assert unasked["paths"] == ["q-balance"] and unasked["outcome"] == "DOCTOR_ATTENTION"
    assert "q-balance" not in searched["paths"]
    assert "not searched" in unasked["detail"]


def test_the_author_declining_over_an_empty_pack_counts_the_questions_the_cap_dropped():
    def no_evidence(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"].update(verdict="evidence_unavailable", abstention_reason="nothing retrieved")
        return value

    outcome = _empty_pack_run(
        {**candidate_hooks.HOOKS, "assess_patient_context": _second_required_question,
         "author_grounded_rehabilitation_plan": no_evidence},
        max_queries=1,
    )
    code, message = _technical_code_and_message(outcome)
    assert code == "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND"
    assert (
        # candidate 33: the need's server-derived conditional query is searched beside
        # the one capped assessment question (2 searched); the cap still names its drop
        "the 2 question(s) searched; 2 more question(s), 1 of them required, "
        "were beyond the search cap and not asked"
    ) in message
    assert "No published evidence matched" not in message
    assert "a new generation asks its questions afresh" in message


def test_an_author_with_no_evidence_over_an_empty_pack_gets_the_same_final_outcome():
    """Only supplementary questions, all empty: the zero-hit stop does not fire,
    the author abstains for want of evidence, and a retry would replay the same
    frozen empty pack, so it is as final as the zero-hit stop."""

    def supplementary_only(req, value):
        value = candidate_hooks.assess(req, value)
        for query in value["evidence_queries"]:
            query["status"] = "SUPPLEMENTARY"
        return value

    def no_evidence(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"].update(verdict="evidence_unavailable", abstention_reason="nothing retrieved")
        return value

    outcome = _empty_pack_run(
        {
            **candidate_hooks.HOOKS,
            "assess_patient_context": supplementary_only,
            "author_grounded_rehabilitation_plan": no_evidence,
        }
    )
    assert outcome.failure == "evidence_unavailable"
    code, message = _technical_code_and_message(outcome)
    assert code == "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND"
    assert "A retry of this job replays the same searches and cannot change that" in message
