"""STAGING 2026-10-16, job 99b33e08 (en, build e6c0b2ef): four required questions
on "total hip arthroplasty" ("acute postoperative red flags", "exercise stop
criteria", two needs) were searched and answered with 0 sources, the exercises
bound to them were withheld as unsupported, and the plan ended draft_incomplete
with one exercise and an empty phase. Measured live against esearch the same
hour: "(total hip arthroplasty) AND (acute postoperative red flags)" = 0 and
the widened form = 0, while the condition under the rehabilitation scope with
the same publication filter and window = 548, and the bare condition thousands.

PubMed ANDs every word of a free-text phrase; the model's wording of a
question ("red flags", "stop criteria") is its label for a concept, not index
vocabulary. The ladder's last rung therefore searches the CONDITION alone under
the product's rehabilitation scope: the sources exist, and the verifier judges
every claim against the passages it is given (EV-2). No word list is involved;
the form that answered is recorded on the search row.
"""

from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import (
    PubMedEvidenceRetriever,
    _pubmed_query_forms,
)
from app.services.rehab import pubmed_service as pubmed


def _question() -> EvidenceQuery:
    return EvidenceQuery(
        condition="total hip arthroplasty",
        intervention="acute postoperative red flags",
        search_condition="total hip arthroplasty",
        search_intervention="acute postoperative red flags",
        query_id="safety-06",
        domain="safety",
    )


def test_the_last_form_is_the_condition_alone():
    forms = _pubmed_query_forms(_question())
    assert forms[-1] == ("total hip arthroplasty", "", "intervention_dropped")
    # The faithful forms still come first and are unchanged.
    assert forms[0][2] == "assessor_search_terms" and forms[0][1] == "(acute postoperative red flags)"


def test_a_question_without_an_intervention_adds_no_duplicate_rung():
    forms = _pubmed_query_forms(EvidenceQuery(condition="total hip arthroplasty", query_id="q"))
    assert [f[2] for f in forms] == ["question_topic"]


@pytest.mark.asyncio
async def test_the_conditions_evidence_answers_a_question_pubmed_cannot_match(monkeypatch):
    seen = []

    async def search(self, condition, intervention, **kwargs):
        seen.append((condition, intervention, kwargs.get("restrict_to_rehab")))
        if intervention:
            return [], pubmed.SearchAuditRecord(condition, intervention, "synthetic", source="pubmed_live")
        row = SimpleNamespace(
            pmid="33333333", title="Rehabilitation after total hip arthroplasty: a systematic review",
            abstract="Postoperative precautions, warning signs and progression after total hip arthroplasty.",
            journal="Synthetic", year="2024", url="https://example.invalid/article",
        )
        return [row], pubmed.SearchAuditRecord(condition, intervention, "synthetic", source="pubmed_live")

    monkeypatch.setattr(pubmed.PubMedService, "search", search)
    retriever = PubMedEvidenceRetriever()
    result = await retriever.retrieve(_question())
    assert [a.pmid for a in result] == ["33333333"]
    # Faithful forms first, each once; the condition alone, unscoped like every form, last.
    assert seen[-1] == ("total hip arthroplasty", "", False)
    assert all(rest != "" for _, rest, _ in seen[:-1])
    forms = [row.get("query_form") for row in retriever.query_audit if row.get("kind") == "pubmed_search"]
    assert forms[-1] == "intervention_dropped"
