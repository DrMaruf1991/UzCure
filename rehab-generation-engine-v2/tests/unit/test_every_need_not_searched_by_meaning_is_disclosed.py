"""A1 (whole-engine audit 2026-10-13, reproduced on 84d10aad and 198f180).

A need whose text the egress guard refuses is ranked by exercise names only.
With one need refused and another embedded, vector_state reads "searched"
(row coverage) and both consumers of that scalar stay silent: the doctor's
retrieval finding (registry_orchestration.retrieval_condition_findings) and the
operator alert (registry_retrieval). Invariant: every need not searched by
meaning is disclosed, by count and reason code, never by its text; both
consumers read one coverage judgment (registry_retrieval.semantic_coverage).
"""
import pytest

from app.core.outbound_query_guard import patient_identity_scope
from app.features.plan_generation.application.pipeline.registry_orchestration import (
    REGISTRY_RETRIEVAL_NEEDS_BY_NAME,
    retrieval_condition_findings,
)
from app.features.plan_generation.domain.retrieval_coverage import semantic_coverage
from tests.unit.test_duplicate_registry_query_cost import Embedder, service


async def _mixed():
    with patient_identity_scope(["Aziza Karimova"]):
        return await service(Embedder()).retrieve(["lift arms for Aziza Karimova", "lift arms"])


@pytest.mark.asyncio
async def test_a_refused_need_beside_a_searched_one_is_disclosed_to_the_doctor():
    result = await _mixed()
    assert result.audit["vector_state"] == "searched"  # rows: every eligible row ranked
    coverage = semantic_coverage(result.audit)
    assert coverage == {"complete": False, "needs_by_name_only": 1, "reasons": ["patient_identity"]}
    findings = retrieval_condition_findings(result.audit)
    assert [f["kind"] for f in findings] == [REGISTRY_RETRIEVAL_NEEDS_BY_NAME]
    assert "1 of 2" in findings[0]["detail"]
    assert "Aziza" not in repr(findings) and "Karimova" not in repr(findings)


@pytest.mark.asyncio
async def test_nothing_is_said_when_every_need_was_searched_by_meaning():
    result = await service(Embedder()).retrieve(["lift arms", "rise from chair"])
    assert semantic_coverage(result.audit)["complete"] is True
    assert retrieval_condition_findings(result.audit) == []


def test_the_new_finding_has_reviewed_copy_in_four_languages():
    from app.features.plan_generation.application.review_localization import _TEXT

    copy = _TEXT["REGISTRY_RETRIEVAL_NEEDS_BY_NAME"]
    assert len(copy) == 4 and all(text.strip() for text in copy)
    assert "ʻ" in copy[2] and any(ch in copy[3] for ch in "ўқғҳ")

