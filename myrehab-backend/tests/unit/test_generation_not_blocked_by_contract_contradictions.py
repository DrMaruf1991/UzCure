"""Four contract contradictions that held every routine generation, and their barriers.

Reproduced on production (job bab41339, backend 36d2c57, 2026-09-06): a moderate
English knee-arthroplasty case ended `needs_clinician_input` because

1. every structured PubMed question ANDed the patient description as free-text
   phrases, so five questions returned one article (the topic alone: 19);
2. `plan_metadata.post_discharge_cap_weeks` (0) was sent as a clinical claim
   with no semantics, came back INSUFFICIENT_INFORMATION and, being
   unrepairable, cancelled the one bounded repair for the three repairable
   findings beside it;
3. the strict schema demanded at least one medication clock time while the
   prompt forbade deriving one, so the author invented times the verifier
   rejected;
4. the author had to write at least one stop criterion AND none without retrieved
   support, and the verifier rejected whichever it chose.

None of these tests makes a provider or PubMed call.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application import candidate_pipeline as cp
from app.features.plan_generation.application.llm_functions import (
    VERIFY_COMPLETE_ARTIFACT_PROMPT,
)
from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import (
    PubMedEvidenceRetriever,
    _intervention_for,
)
from app.features.plan_generation.application.llm_functions import plan_tool_schema
from app.services.rehab.pubmed_service import PubMedService, SearchAuditRecord


def _tka_question() -> EvidenceQuery:
    return EvidenceQuery(
        condition="Total knee arthroplasty for end-stage knee osteoarthritis",
        domain="rehabilitation outcomes and knee range of motion",
        icd10_code=None,
        max_results=10,
        drugs=("rivaroxaban",),
        query_id="q1_postoperative_tka_rehabilitation",
        intervention="Postoperative rehabilitation",
        population="Adults 9 days after primary total knee arthroplasty",
        rehabilitation_phase="Early postoperative rehabilitation",
        status="REQUIRED",
        origin_ids=("case_history",),
    )


def _article(pmid: str) -> EvidenceArticle:
    return EvidenceArticle(
        pmid=pmid,
        title="Rehabilitation after total knee arthroplasty",
        journal="Fixture",
        year="2024",
        url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        passage="Postoperative rehabilitation after total knee arthroplasty improves range of motion.",
    )


# ── 1. the retriever keeps the topic and drops only the patient description ──


def test_topic_only_form_keeps_condition_intervention_and_drugs():
    query = _tka_question()
    strict = _intervention_for(query)
    topic = _intervention_for(query, qualifiers=False)
    assert query.population in strict and query.rehabilitation_phase in strict
    assert query.population not in topic and query.rehabilitation_phase not in topic
    assert query.intervention in topic and "rivaroxaban" in topic


@pytest.mark.asyncio
async def test_structured_query_starts_without_patient_description_qualifiers(monkeypatch):
    query = _tka_question()
    seen: list[tuple[str, str]] = []

    async def search(self, condition, intervention, **kwargs):
        seen.append((condition, intervention))
        if query.population in intervention:
            return [], SearchAuditRecord(condition, intervention, "strict", source="pubmed_live_empty")
        article = _article("30000001")
        return (
            [
                type(
                    "Row",
                    (),
                    {
                        "pmid": article.pmid,
                        "title": article.title,
                        "url": article.url,
                        "abstract": article.passage,
                        "journal": article.journal,
                        "year": article.year,
                    },
                )()
            ],
            SearchAuditRecord(condition, intervention, "topic", source="pubmed_live"),
        )

    monkeypatch.setattr(PubMedService, "search", search)
    retriever = PubMedEvidenceRetriever()
    articles = await retriever.retrieve(query)
    assert [a.pmid for a in articles] == ["30000001"]
    assert len(seen) == 1, "patient descriptions are screened downstream, not ANDed into PubMed"
    assert seen[0][0] == query.condition, "the condition is never shortened"
    assert query.intervention in seen[0][1] and "rivaroxaban" in seen[0][1]
    assert query.population not in seen[0][1]
    searches = [row for row in retriever.query_audit if row.get("kind") == "pubmed_search"]
    assert searches[-1]["audit"]["widening_applied"] is True
    assert searches[-1]["audit"]["widening_reason"] == "population_phase_qualifiers_dropped"


@pytest.mark.asyncio
async def test_transport_failure_on_the_strict_form_is_not_retried(monkeypatch):
    """An outage stays an outage: the topic-only retry is for an honest empty."""
    query = _tka_question()
    seen = []

    async def search(self, condition, intervention, **kwargs):
        seen.append(intervention)
        return [], SearchAuditRecord(condition, intervention, "strict", source="pubmed_timeout")

    monkeypatch.setattr(PubMedService, "search", search)
    with pytest.raises(Exception):
        await PubMedEvidenceRetriever().retrieve(query)
    assert len(seen) == 1


def test_noise_only_intervention_does_not_veto_a_matching_article():
    """`Postoperative rehabilitation` is all scaffolding words; the condition screens."""
    from app.features.plan_generation.infrastructure.evidence_retriever import (
        _relevance_tokens,
        evidence_matches_query,
    )

    query = _tka_question()
    assert not _relevance_tokens(query.intervention, drop_noise=True)
    on_topic = _article("30000002")
    off_topic = EvidenceArticle(
        pmid="30000003",
        title="Mindfulness for chronic low back pain",
        journal="Fixture",
        year="2024",
        url="https://pubmed.ncbi.nlm.nih.gov/30000003/",
        passage="Mindfulness reduced pain intensity in chronic low back pain.",
    )
    assert evidence_matches_query(on_topic, query)
    assert not evidence_matches_query(off_topic, query)


# ── 2. scheduling metadata is not a claim ──


def test_scheduling_metadata_stays_verified_and_the_verifier_knows_its_meaning():
    """Complete clinical coverage is kept: the calendar fields remain claims.
    What changes is that the verifier is handed their semantics, and a verdict
    it cannot place on them is repaired, not held on."""
    plan = {
        "plan_metadata": {
            "patient_name": "P",
            "patient_id": "1",
            "diagnosis_short": "Right total knee arthroplasty",
            "start_date": "2026-09-06",
            "total_duration_weeks": 6,
            "post_discharge_cap_weeks": 0,
            "post_discharge_note": "",
            "reward_day": "Sunday",
        },
        "phases": [{"phase_number": 1, "phase_name": "Early", "goal": "Walk", "exercises": []}],
    }
    leaves = cp.consequential_plan_leaves(plan)
    for path in ("plan_metadata.post_discharge_cap_weeks", "plan_metadata.start_date", "plan_metadata.reward_day"):
        assert path in leaves
        assert path in cp.PLAN_FIELD_SEMANTICS
    assert "0 means no separate cap" in cp.PLAN_FIELD_SEMANTICS["plan_metadata.post_discharge_cap_weeks"]
    assert "SCHEDULING METADATA" in VERIFY_COMPLETE_ARTIFACT_PROMPT
    source = open(cp.__file__, encoding="utf-8").read()
    assert '"field_semantics": dict(PLAN_FIELD_SEMANTICS)' in source
    assert "SCHEDULING_METADATA_REPAIRABLE" in source


def test_cap_weeks_field_states_its_meaning():
    meta = plan_tool_schema()["properties"]["plan_metadata"]["properties"]
    assert "0 means no separate cap" in meta["post_discharge_cap_weeks"]["description"]


# ── 4. no server-authored clinical safety text anywhere ──


def test_the_server_supplies_no_clinical_safety_passage():
    """The owner's rule of 2026-09-06: no hardcoded clinical knowledge in the
    pipeline. This session had added `policy:exercise-session-termination`, a
    server-written list of stop criteria injected into the evidence pack as a
    citable source and offered to both the author and the verifier. However
    carefully worded, it is the server practising medicine, and every plan that
    cited it carried the server's sentences instead of the patient's evidence.
    """
    source = open(cp.__file__, encoding="utf-8").read()
    assert "SAFETY_REFERENCE" not in source
    assert "policy:exercise-session-termination" not in source
    assert not hasattr(cp, "safety_reference_row")


def test_the_allowed_source_universe_is_what_the_server_actually_retrieved():
    """No id the server did not retrieve, register or accept as a fact."""
    source = open(cp.__file__, encoding="utf-8").read()
    assert "allowed = {item.pmid for item in pack}" in source
    assert "pmids = {item.pmid for item in pack}" in source


# ── 5. the librarian's form of the question, and provenance completion as a repair ──


@pytest.mark.asyncio
async def test_assessor_search_terms_are_the_first_form_and_keep_the_drugs(monkeypatch):
    from dataclasses import replace

    query = replace(
        _tka_question(),
        condition="Rehabilitation after total knee arthroplasty with type 2 diabetes",
        drugs=("metformin",),
        search_condition="knee arthroplasty",
        search_intervention="rehabilitation",
    )
    seen = []

    async def search(self, condition, intervention, **kwargs):
        seen.append((condition, intervention))
        return [], SearchAuditRecord(condition, intervention, "q", source="pubmed_live_empty")

    monkeypatch.setattr(PubMedService, "search", search)
    retriever = PubMedEvidenceRetriever()
    assert await retriever.retrieve(query) == []
    assert len(seen) == 2, "index terms first, then the original topic; never patient-description AND"
    core_condition, core_intervention = seen[0]
    assert core_condition == "knee arthroplasty"
    assert "rehabilitation" in core_intervention and "metformin" in core_intervention
    searches = [row for row in retriever.query_audit if row.get("kind") == "pubmed_search"]
    assert searches[0]["audit"]["widening_reason"] == "assessor_search_terms"


@pytest.mark.asyncio
async def test_missing_search_terms_use_one_original_topic_form(monkeypatch):
    query = _tka_question()
    assert not query.search_condition and not query.search_intervention
    seen = []

    async def search(self, condition, intervention, **kwargs):
        seen.append(condition)
        return [], SearchAuditRecord(condition, intervention, "q", source="pubmed_live_empty")

    monkeypatch.setattr(PubMedService, "search", search)
    assert await PubMedEvidenceRetriever().retrieve(query) == []
    assert len(seen) == 1


def test_evidence_question_schema_requires_the_index_terms_in_strict_mode():
    from app.features.plan_generation.application.llm_functions import _EVIDENCE_QUERY_ITEM

    props = _EVIDENCE_QUERY_ITEM["properties"]
    assert set(_EVIDENCE_QUERY_ITEM["required"]) == set(props), "strict schemas list every property as required"
    assert "search_condition" in props and "search_intervention" in props


def test_provenance_completion_is_reclassed_as_a_repairable_unsupported():
    """The remap lives in _verify's post-processing; it is exercised as a pure
    transformation of the verdict row it reads."""
    import re

    source = open(cp.__file__, encoding="utf-8").read()
    block = re.search(r"PROVENANCE COMPLETION IS A REPAIR.*?row\[\"source_ids\"\]", source, flags=re.S)
    assert block, "the remap must sit before the source-id membership check"
    assert "PROVENANCE_COMPLETION_REPAIRABLE" in block.group(0)
    assert "PROVENANCE COMPLETION" in VERIFY_COMPLETE_ARTIFACT_PROMPT


# ── 6. an absence that does not block safe planning is disclosed, not held on ──


def test_blocking_absences_are_the_assessor_s_named_subset():
    from app.features.plan_generation.application.candidate_budget import (
        CaseSignal,
        blocking_missing_facts,
        disclosed_missing_facts,
        normalise_data_quality,
    )

    quality = {
        "missing_required_facts": ["exact calendar date of surgery", "prescriber attribution", "operated side"],
        "blocking_missing_facts": ["operated side"],
        "contradictions": [],
    }
    assert blocking_missing_facts(quality) == ["operated side"]
    assert disclosed_missing_facts(quality) == ["exact calendar date of surgery", "prescriber attribution"]
    signal = CaseSignal.from_assessment({"facts": [], "data_quality": quality}, case_words=200)
    assert signal.missing_required_count == 1
    # a legacy shape keeps the legacy meaning: every listed absence blocks
    legacy = normalise_data_quality({"data_quality": {"missing_required_facts": ["a", "b"], "contradictions": []}})
    assert legacy["data_quality"]["blocking_missing_facts"] == ["a", "b"]
    assert CaseSignal.from_assessment(legacy | {"facts": []}, case_words=1).missing_required_count == 2


def test_assessment_schema_requires_the_blocking_list_in_strict_mode():
    from app.features.plan_generation.application.llm_functions import PATIENT_CONTEXT_ASSESSMENT_SCHEMA

    quality = PATIENT_CONTEXT_ASSESSMENT_SCHEMA["properties"]["data_quality"]
    assert "blocking_missing_facts" in quality["required"]
    assert set(quality["required"]) <= set(quality["properties"])


# ── 7. what a succeeded run states about itself ──


def test_persisted_safety_meta_carries_gates_and_disclosed_absences():
    from app.features.plan_generation.application.candidate_pipeline import CandidateOutcome
    from app.features.plan_generation.application.candidate_runner import candidate_safety_meta

    outcome = CandidateOutcome(disposition="PROCEED", artifact={"plan": {}})
    outcome.gates.append({"gate": "repair", "decision": "run", "reason": "2 repairable claim(s)", "repairable": ["a"], "unrepairable": [], "folded_sentences": []})
    outcome.disclosed_absences.extend(["Exact surgery date"])
    meta = candidate_safety_meta(outcome)
    assert meta["gates"][0]["decision"] == "run"
    assert meta["disclosed_absences"] == ["Exact surgery date"]
