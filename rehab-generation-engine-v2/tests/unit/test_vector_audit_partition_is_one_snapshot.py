"""A2 (whole-engine audit 2026-10-13): the retrieval audit counted current/stale/missing vectors in one read
(coverage) and ranked in another; it then moved the difference into "stale". A vector filled by maintenance
between the two reads was ranked but still counted missing, so the audit said current=4, stale=-1, missing=1:
an impossible partition presented as measured state.

Invariant: the vector partition the audit reports is the one the ranking read, from that read's own snapshot;
every count is >= 0 and current + stale + missing equals the eligible rows."""
from app.features.plan_generation.infrastructure.registry_retrieval import RegistryRetrievalService
from app.features.plan_generation.infrastructure.registry_search_document import (
    StaticRegistryRowSource,
    content_sha256,
)
from tests.features.plan_generation.infrastructure.test_registry_semantic_retrieval import (
    ROWS,
    _DatabaseRankingVectors,
    _RecordingEmbedder,
    _sync,
)


def _partition(audit):
    return audit["rows_with_vectors"], audit["rows_with_stale_vector"], audit["rows_without_vector"]


async def _retrieve(store):
    service = RegistryRetrievalService(rows=StaticRegistryRowSource(ROWS), vectors=store,
                                       embedder=_RecordingEmbedder(), top_k=4, run_sync=_sync)
    return await service.retrieve(["walking at home"])


async def test_a_vector_filled_between_coverage_and_ranking_is_counted_once_and_never_negative():
    store = _DatabaseRankingVectors(_RecordingEmbedder().model, ROWS)
    walk = next(r for r in ROWS if r.exercise_id == "D_WALK_001")
    del store._hashes["D_WALK_001"]                                    # coverage: no vector yet
    store.changed_after_coverage = {"D_WALK_001": content_sha256(walk)}  # maintenance filled it before ranking
    result = await _retrieve(store)
    assert "D_WALK_001" in {c.exercise_id for c in result.needs[0].candidates if c.vector_rank}
    assert _partition(result.audit) == (len(ROWS), 0, 0)
    assert result.audit["vector_state"] == "searched"


async def test_a_vector_made_stale_between_coverage_and_ranking_is_counted_stale_from_the_ranking_read():
    store = _DatabaseRankingVectors(_RecordingEmbedder().model, ROWS)
    store.changed_after_coverage = {"C_CALF_001": "f" * 64}
    result = await _retrieve(store)
    assert _partition(result.audit) == (len(ROWS) - 1, 1, 0)
    assert result.audit["vector_state"] == "searched_partial"


async def test_a_store_that_answers_no_partition_is_refused_and_the_search_says_so():
    """A rank answer that is not a partition of the rows asked about (the retired bare row count, or an
    impossible negative) is never folded into the audit: the meaning arm is stated unavailable."""
    class _Bare(_DatabaseRankingVectors):
        def rank(self, **kwargs):
            rankings, partition = super().rank(**kwargs)
            return rankings, partition["current"]

    result = await _retrieve(_Bare(_RecordingEmbedder().model, ROWS))
    assert result.audit["vector_state"] == "unavailable:ValueError"
    assert not any(c.vector_rank for n in result.needs for c in n.candidates)
