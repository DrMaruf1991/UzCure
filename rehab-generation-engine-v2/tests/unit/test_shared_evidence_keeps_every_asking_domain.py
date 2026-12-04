"""An article two questions returned carries both questions' domain labels.

LEDGER C2-4: _retrieve fanned each answer out per asking domain "so a question
three domains asked must not collapse into one domain's slot", then the PMID
merge kept only the first copy's domain, so the label Calls 2 and 3 read beside
a shared passage named one of the questions only. (C2-2 and C2-5 in the same
commit are comment corrections: the emptied-safety lock is enforced at
approval; prune_plan does not remove dependent prose.)
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.ports import EvidenceArticle
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD


class OneArticle:
    async def retrieve(self, query):
        return [EvidenceArticle(pmid="12345678", title="t", journal="j", year="2024",
                                url="https://pubmed.ncbi.nlm.nih.gov/", passage="p", domain=query.domain)]


def test_a_shared_article_is_labelled_with_every_asking_domain():
    pipe = CandidatePipeline(llm=None, evidence_retriever=OneArticle(), exercise_repo=None,
                             policy=bundle_from_payload(BENCH_POLICY_PAYLOAD))
    planned = [
        {"query_id": "a", "condition": "knee arthroplasty", "intervention": "exercise", "domain": "exercise"},
        {"query_id": "b", "condition": "knee arthroplasty pain", "intervention": "walking", "domain": "exercise safety"},
    ]
    pack = asyncio.run(pipe._retrieve(planned))
    assert len(pack) == 1
    assert set(pack[0].query_ids) == {"a", "b"}
    assert set(pack[0].domain.split("; ")) == {"exercise", "exercise safety"}
