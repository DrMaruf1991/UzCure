"""A1 reproduction with the pre-existing API only: a mixed refusal is not disclosed."""
import pytest

from app.core.outbound_query_guard import patient_identity_scope
from app.features.plan_generation.application.pipeline.registry_orchestration import retrieval_condition_findings
from tests.unit.test_duplicate_registry_query_cost import Embedder, service


@pytest.mark.asyncio
async def test_mixed_egress_refusal_reaches_the_doctor_as_a_finding():
    with patient_identity_scope(["Aziza Karimova"]):
        result = await service(Embedder()).retrieve(["lift arms for Aziza Karimova", "lift arms"])
    assert result.audit["embedding_egress_refused"] == [{"need_index": 0, "reason": "patient_identity"}]
    assert retrieval_condition_findings(result.audit) != [], (result.audit["vector_state"], "no doctor finding")


@pytest.mark.asyncio
async def test_mixed_egress_refusal_alerts_the_operator_without_the_need_text(caplog, monkeypatch):
    """The real alert path (retrieve_registry_by_need) over the real mixed retrieval result."""
    import logging

    from app.features.plan_generation.infrastructure.registry_retrieval import retrieve_registry_by_need

    svc = service(Embedder())
    with patient_identity_scope(["Aziza Karimova"]):
        mixed = await svc.retrieve(["lift arms for Aziza Karimova", "lift arms"])
    assert mixed.audit["vector_state"] == "searched"

    async def same_result(*args, **kwargs):
        return mixed

    async def load(ids):
        return {}

    monkeypatch.setattr(svc, "retrieve", same_result)
    with caplog.at_level(logging.ERROR):
        await retrieve_registry_by_need(
            svc, [{"need_id": "n1", "query": "lift arms (refused)"}, {"need_id": "n2", "query": "lift arms"}],
            plan_language="en", load_rows=load,
        )
    assert "code=REGISTRY_SEMANTIC_SEARCH_DEGRADED" in caplog.text
    assert "Aziza" not in caplog.text and "Karimova" not in caplog.text
