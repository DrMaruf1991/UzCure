"""IA-09: two retrieval contracts must not both be reachable for new work.

A current ASSESS answer always carries `retrieval_needs` (strict wire). When it is
empty, the pipeline used to fall through to the legacy lexical `pool_for` (40 rows
by specialty/condition) as if the assessment were a legacy checkpoint. Now: no
library candidates and the named finding registry_needs_absent. Both ways: a legacy
checkpoint (field absent) still replays the legacy pool; needs still go per need.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.pipeline.registry_orchestration import (
    REGISTRY_NEEDS_ABSENT,
    retrieval_needs_absent_findings,
)
from app.features.plan_generation.application.review_localization import finding_detail
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.unit.test_minimum_staging_policy import policy_payload


class _Registry:
    def __init__(self):
        self.pool_requests, self.need_requests = [], []

    async def pool_for(self, **kwargs):
        self.pool_requests.append(kwargs)
        return []

    async def registry_by_need(self, **kwargs):
        self.need_requests.append(kwargs)
        return {"exercises": [], "needs": [{"need_id": "n1", "candidates": []}], "audit": {}}


def _candidates(assessment):
    registry = _Registry()
    pipeline = CandidatePipeline(llm=object(), exercise_repo=registry, evidence_retriever=object(),
                                 policy=bundle_from_payload(policy_payload()), provider_name="openai")
    pool = asyncio.run(pipeline._registry_candidates(assessment, "ru"))
    return registry, pool


TARGETING = {"specialties": ["neuro"], "condition_keywords": ["stroke_ischemic"]}


def test_a_current_assessment_that_named_no_need_gets_no_legacy_pool_and_a_named_finding():
    assessment = {"registry_targeting": TARGETING, "retrieval_needs": []}
    registry, pool = _candidates(assessment)
    assert registry.pool_requests == [] and registry.need_requests == []
    assert list(pool) == [] and pool.by_need == []
    findings = retrieval_needs_absent_findings(assessment)
    assert [f["kind"] for f in findings] == [REGISTRY_NEEDS_ABSENT]
    # The doctor reads it in every plan language.
    texts = {lang: finding_detail(findings[0], lang) for lang in ("en", "ru", "uz", "uz-cyrl")}
    assert all(texts.values()) and len(set(texts.values())) == 4, texts


def test_a_legacy_checkpoint_without_the_field_still_replays_the_legacy_pool():
    assessment = {"registry_targeting": TARGETING}
    registry, _ = _candidates(assessment)
    assert len(registry.pool_requests) == 1 and registry.need_requests == []
    assert retrieval_needs_absent_findings(assessment) == []


def test_named_needs_are_searched_per_need():
    assessment = {"registry_targeting": TARGETING,
                  "retrieval_needs": [{"need_id": "n1", "query": "gait training", "origin_ids": ["f1"]}]}
    registry, _ = _candidates(assessment)
    assert registry.pool_requests == [] and len(registry.need_requests) == 1
    assert retrieval_needs_absent_findings(assessment) == []
