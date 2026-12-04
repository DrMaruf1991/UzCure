"""Repeated need text must not buy duplicate embeddings or merge need identities."""
import pytest
from app.features.plan_generation.infrastructure.registry_retrieval import RegistryRetrievalService
from app.features.plan_generation.infrastructure.registry_search_document import RegistrySearchRow, StaticRegistryRowSource, content_sha256

ROWS = [RegistrySearchRow("E1", "Stand from chair", aliases=("Chair stand",)), RegistrySearchRow("E2", "Arm lift")]
class Vectors:
    def vectors(self, **kwargs): return {"E1": [1., 0.], "E2": [0., 1.]}
    def stored_hashes(self, **kwargs): return {r.exercise_id: content_sha256(r) for r in ROWS}
class Embedder:
    model = "fixture"
    def __init__(self): self.sent = []
    async def embed(self, texts, **kwargs):
        self.sent.append(list(texts))
        return [[0., 1.] if q == "lift arms" else [1., 0.] for q in texts]
async def inline(fn): return fn()

def service(embedder):
    return RegistryRetrievalService(rows=StaticRegistryRowSource(ROWS),vectors=Vectors(),embedder=embedder,top_k=2,run_sync=inline)

@pytest.mark.asyncio
async def test_duplicate_normalized_queries_share_one_embedding_but_keep_each_need():
    embedder=Embedder()
    result=await service(embedder).retrieve(["Chair stand", "rise from chair", "rise   from chair", "lift arms"])
    # FIT-1: the maintained alias is embedded too (for its alternatives); duplicates still share one.
    assert embedder.sent == [["Chair stand", "rise from chair", "lift arms"]]
    assert [n.need_index for n in result.needs] == [0,1,2,3]
    assert [n.candidates[0].exercise_id for n in result.needs] == ["E1","E1","E1","E2"]
    assert result.audit["embedding_queries"] == 3
    assert result.needs[0].candidates[0].identity_match == "exact_maintained_identity"

@pytest.mark.asyncio
async def test_similar_but_different_queries_are_not_collapsed_as_clinical_equivalents():
    embedder=Embedder()
    result=await service(embedder).retrieve(["rise from chair", "assisted rise from chair"])
    assert embedder.sent == [["rise from chair", "assisted rise from chair"]]
    assert len(result.needs)==2

@pytest.mark.asyncio
async def test_a_known_id_needs_no_embedding_and_a_maintained_name_is_ranked_for_alternatives():
    """REWRITTEN for FIT-1 (staging hip 092c21f0 chair_transfer): a maintained-name match used to skip the
    embedding and collapse the offer to that one row; it is now ranked by meaning so that
    alternatives fill the need. Only a stored id is resolved without an embedding."""
    embedder=Embedder()
    result=await service(embedder).retrieve(["E1", "Chair stand", "Stand from chair"])
    assert embedder.sent == [["Chair stand", "Stand from chair"]]
    assert len(result.needs)==3
    assert result.audit["embedding_queries"] == 2
    assert [n.candidates[0].exercise_id for n in result.needs] == ["E1", "E1", "E1"]
    # A stored id carries no meaning to rank: its alternatives are lexical only (none here).
    assert [len(n.candidates) for n in result.needs] == [1, 2, 2]

