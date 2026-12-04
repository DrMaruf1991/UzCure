"""The evidence window keeps every question that answered in time.

LEDGER audit-7 §35 (and audit-7 F6), handed over by the provider/evidence wave:
retrieval ran under one asyncio.timeout over all questions; when the slowest
question (NCBI: 3 attempts x connect 10 s + read 15 s per request) ran past the
window, the job stopped as EVIDENCE_SOURCE_UNREACHABLE and the questions that
had already answered were discarded. Now searches still running at the window's
end are cancelled (none outlives it), the answered ones are kept, and an
unanswered REQUIRED question is a disclosed gap the doctor decides on.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.application.review_localization import finding_detail
from tests.unit.test_evidence_is_bounded_cached_and_cited import CASE, _pipeline
from tests.bench.fixtures import BenchEvidence


def test_a_slow_required_question_does_not_cost_the_answered_one():
    class OneSlow(BenchEvidence):
        async def retrieve(self, query):
            if query.query_id == "q-exercise":
                await asyncio.sleep(10)
            return await super().retrieve(query)

    outcome = asyncio.run(
        _pipeline(OneSlow(), evidence_deadline_s=0.3).run(
            case_text=CASE, target_language="en", source_ids=["src-1"]
        )
    )
    assert outcome.disposition == "PROCEED", outcome.failure
    assert outcome.artifact is not None
    assert outcome.evidence_pack_size > 0, "the question that answered keeps its sources"
    late = [f for f in outcome.findings if f.get("kind") == "required_evidence_deadline_reached"]
    assert late and late[0]["paths"] == ["q-exercise"]
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert finding_detail(late[0], language)
