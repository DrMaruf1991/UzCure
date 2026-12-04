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
from tests.pipeline_source import pipeline_source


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
    # The form is the retriever's fact on its own row; PubMed's date-widening
    # flag stays PubMed's (DPB-4).
    assert searches[-1]["query_form"] == "population_phase_qualifiers_dropped"
    assert searches[-1]["audit"]["widening_applied"] is False


@pytest.mark.asyncio
async def test_transport_failure_on_the_strict_form_is_not_retried(monkeypatch):
    """An outage stays an outage: the topic-only retry is for an honest empty.

    The retriever no longer raises for an unreachable source inside a
    generation: the question becomes a disclosed evidence gap (application/
    evidence_gaps) instead of stopping the plan. What must not change: it is
    recorded as a FAILED retrieval of an unavailable source - never as a search
    that reached PubMed and found nothing - and the outage is not searched again."""
    query = _tka_question()
    seen = []

    async def search(self, condition, intervention, **kwargs):
        seen.append(intervention)
        return [], SearchAuditRecord(condition, intervention, "strict", source="pubmed_timeout")

    monkeypatch.setattr(PubMedService, "search", search)
    retriever = PubMedEvidenceRetriever()
    assert await retriever.retrieve(query) == []
    assert len(seen) == 1
    audit = {row.get("kind"): row for row in retriever.query_audit}
    assert audit["retrieval_summary"]["outcome"] == "failed"
    assert audit["evidence_source_gap"]["reason"] == "source_unavailable"
    assert audit["pubmed_search"]["audit"]["source"] == "pubmed_timeout"


@pytest.mark.asyncio
async def test_noise_only_intervention_does_not_veto_a_matching_article(monkeypatch):
    """`Postoperative rehabilitation` is all scaffolding words. No word-overlap
    screen re-judges what PubMed returned for the question (EV-2): the article
    reaches the pipeline, and the verifier judges it against the passage."""
    query = _tka_question()
    on_topic = _article("30000002")

    async def search(self, condition, intervention, **kwargs):
        row = type("Row", (), {"pmid": on_topic.pmid, "title": on_topic.title, "url": on_topic.url,
                               "abstract": on_topic.passage, "journal": on_topic.journal,
                               "year": on_topic.year})()
        return [row], SearchAuditRecord(condition, intervention, "q", source="pubmed_live")

    monkeypatch.setattr(PubMedService, "search", search)
    assert [a.pmid for a in await PubMedEvidenceRetriever().retrieve(query)] == ["30000002"]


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
    source = pipeline_source()
    assert '"field_semantics": dict(PLAN_FIELD_SEMANTICS)' in source
    # C.6-1: a refused calendar field goes to the doctor, never a paid repair.
    assert "SCHEDULING_METADATA_FOR_DOCTOR" in source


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
    source = pipeline_source()
    assert "SAFETY_REFERENCE" not in source
    assert "policy:exercise-session-termination" not in source
    assert not hasattr(cp, "safety_reference_row")


def test_the_allowed_source_universe_is_what_the_server_actually_retrieved():
    """No id the server did not retrieve, register or accept as a fact."""
    source = pipeline_source()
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
    # Index terms first, then the original topic, both with the drug; only then
    # the same two without the drug (EV-3), then condition-only with the drug retained.
    # Never a patient-description AND.
    assert len(seen) == 6
    core_condition, core_intervention = seen[0]
    assert core_condition == "knee arthroplasty"
    assert "rehabilitation" in core_intervention and "metformin" in core_intervention
    assert "metformin" in seen[1][1]
    assert all("metformin" not in intervention for _, intervention in seen[2:4])
    assert seen[4:] == [("knee arthroplasty", "((metformin))"), (query.condition, "((metformin))")]
    searches = [row for row in retriever.query_audit if row.get("kind") == "pubmed_search"]
    assert searches[0]["query_form"] == "assessor_search_terms"
    assert searches[2]["query_form"] == "assessor_search_terms+drug_qualifier_dropped"
    assert [row["query_form"] for row in searches[4:]] == ["intervention_dropped", "intervention_dropped"]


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
    # Targeted topic with and without the drug, then the recorded intervention-free fallback.
    assert seen == [query.condition] * 3


def test_evidence_question_schema_requires_the_index_terms_in_strict_mode():
    from app.features.plan_generation.application.llm_functions import _EVIDENCE_QUERY_ITEM

    from app.features.plan_generation.infrastructure.openai_provider import _to_openai_strict_schema

    props = _EVIDENCE_QUERY_ITEM["properties"]
    # SPEC-X5: `safety_question` is optional SERVER-side only, so a recorded
    # assessment without it stays valid (the progression_need precedent, PL-2);
    # every other property is required as before.
    # B2B: `safety_domain` is optional server-side for the same reason.
    # EXT (E4): `need_id`, the typed link of a conditional exercise question to
    # its exercise need, is optional server-side for the same reason.
    assert set(_EVIDENCE_QUERY_ITEM["required"]) == set(props) - {"safety_question", "safety_domain", "need_id"}, (
        "strict schemas list every property as required"
    )
    # The strict wire still makes the model answer every property, that one included.
    assert set(_to_openai_strict_schema(_EVIDENCE_QUERY_ITEM)["required"]) == set(props)
    assert "search_condition" in props and "search_intervention" in props


def test_provenance_completion_is_reclassed_as_a_repairable_unsupported():
    """The remap lives in _verify's post-processing; it is exercised as a pure
    transformation of the verdict row it reads."""
    import re

    source = pipeline_source()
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
