"""Embedding egress guard (external audit 2026-10-10, S5; same rule as R7).

Root: registry_retrieval sent every unresolved need, and embedding_provider
dispatched every query text, to the embedding provider with no identifier
check, although needs are case-derived. Invariant: a need carrying an e-mail,
date, phone, id number or the patient's record name never reaches the embedding
request; that need is ranked lexically, its reason code is recorded (no text),
and retrieval for every other need continues.
"""
import pytest

from app.core.outbound_query_guard import OutboundQueryRefused, patient_identity_scope
from app.features.plan_generation.application.ports import QUERY_EMBEDDING_PURPOSE
from tests.unit.test_duplicate_registry_query_cost import Embedder, service


@pytest.mark.asyncio
@pytest.mark.parametrize("need, reason", [
    ("lift arms for Aziza Karimova", "patient_identity"),
    ("lift arms born 12.03.1961", "date"),
    ("lift arms call +998 90 123 45 67", "phone"),
    ("lift arms aziza@example.com", "email"),
])
async def test_identifier_in_a_need_never_reaches_the_embedding_request(need, reason):
    embedder = Embedder()
    with patient_identity_scope(["Aziza Karimova"]):
        result = await service(embedder).retrieve([need, "lift arms"])
    sent = [t for batch in embedder.sent for t in batch]
    assert need not in sent and sent == ["lift arms"]
    assert result.audit["embedding_egress_refused"] == [{"need_index": 0, "reason": reason}]
    assert len(result.needs) == 2  # generation continues: the refused need is still ranked
    assert result.needs[1].candidates[0].exercise_id == "E2"
    assert "Aziza" not in repr(result.audit) and "998" not in repr(result.audit)


@pytest.mark.asyncio
async def test_all_needs_refused_sends_no_embedding_and_still_returns_lexical_candidates():
    embedder = Embedder()
    with patient_identity_scope(["Aziza Karimova"]):
        result = await service(embedder).retrieve(["rise from chair Karimova"])
    assert embedder.sent == []
    assert result.audit["embedding_egress_refused"][0]["reason"] == "patient_identity"
    assert len(result.needs) == 1
    assert result.audit["vector_state"] == "egress_refused"


@pytest.mark.asyncio
async def test_provider_refuses_identifier_query_text_before_any_dispatch():
    from app.features.plan_generation.infrastructure import embedding_provider as ep

    class Inner:
        model = "m"
        called = False

        async def embed_batch(self, texts):
            Inner.called = True
            raise AssertionError("dispatched")

    p = ep.RecordingEmbeddingProvider(Inner(), provider_name="x", usd_per_mtok=1.0)
    with patient_identity_scope(["Aziza Karimova"]):
        with pytest.raises(OutboundQueryRefused) as err:
            await p.embed(["knee flexion Karimova"], purpose=QUERY_EMBEDDING_PURPOSE)
    assert err.value.reason == "patient_identity" and not Inner.called
