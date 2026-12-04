"""Failed retrieval and a real zero-hit search have distinct fail-closed states."""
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

from app.features.plan_generation.application.candidate_runner import CandidateTechnicalFailure, to_generation_outcome
from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointEvidenceRetriever
from app.features.plan_generation.infrastructure.evidence_retriever import EvidenceUnavailable
from app.services.generation_episode import public_failure
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint
from tests.unit.test_candidate_three_stage_pipeline import _pipeline, CASE


@pytest.mark.asyncio
@pytest.mark.parametrize("outage", [True, False])
async def test_outage_is_technical_and_zero_hits_is_evidence_unavailable(outage):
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
    assert len(provider.calls) == 1 and outcome.artifact is None
    if outage:
        assert outcome.disposition == "TECHNICAL_FAILURE"
        with pytest.raises(CandidateTechnicalFailure) as raised:
            to_generation_outcome(outcome, "en")
        assert raised.value.code == "EVIDENCE_SOURCE_UNREACHABLE"
        assert raised.value.forensic_trace["evidence_query_audit"][0]["outcome"] == "failed"
        assert not store.entries  # a failed search is never frozen as zero hits
        # An outage says nothing about the case: the same request can succeed.
        assert public_failure("failed", raised.value.code) == ("technical", True)
    else:
        # C4: a search that completed and found nothing is a technical failure
        # under its own code, not a clinical hold. The empty answer is frozen in
        # the checkpoint, so a retry cannot change it, and the doctor is told so.
        assert outcome.disposition == "TECHNICAL_FAILURE"
        with pytest.raises(CandidateTechnicalFailure) as raised:
            to_generation_outcome(outcome, "en")
        assert raised.value.code == "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND"
        assert public_failure("failed", raised.value.code) == ("technical", False)
        # What is certain is only that THIS job replays its frozen searches; a
        # new generation may ask layer 1's questions differently.
        assert "Retrying this job will not change that." in raised.value.message
        assert "regenerating" not in raised.value.message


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
    with pytest.raises(CandidateTechnicalFailure) as raised:
        to_generation_outcome(outcome, "en")
    return raised.value.code, raised.value.message


def test_zero_hits_after_the_cap_dropped_a_required_question_says_how_many_were_not_asked():
    def a_second_required_question(req, value):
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

    outcome = _empty_pack_run(
        {**candidate_hooks.HOOKS, "assess_patient_context": a_second_required_question},
        max_queries=1,
    )
    code, message = _technical_code_and_message(outcome)
    assert code == "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND"
    assert (
        "the 1 question(s) searched; 2 more question(s), 1 of them required, "
        "were beyond the search cap and not asked"
    ) in message
    assert "Retrying this job will not change that." in message


def test_zero_hits_after_the_cap_dropped_only_supplementary_questions_still_counts_them():
    # The cap keeps the one REQUIRED search and drops the SUPPLEMENTARY one; the
    # doctor is still told a question went unasked, not "this case's questions".
    outcome = _empty_pack_run(dict(candidate_hooks.HOOKS), max_queries=1)
    code, message = _technical_code_and_message(outcome)
    assert code == "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND"
    assert (
        "the 1 question(s) searched; 1 more question(s) were beyond the search cap and not asked"
    ) in message
    assert "this case's questions" not in message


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
    assert public_failure("failed", code) == ("technical", False)
    assert "Retrying this job will not change that." in message
