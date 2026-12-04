"""A3 (whole-engine audit 2026-10-13): the OpenAI embedding adapter sorted the returned rows and checked only
their count. A response with duplicate indices, another model, a zero vector or a NaN component was accepted
and its vectors ranked the registry (a zero or NaN vector has no cosine; a duplicate index pairs one query
with another query's meaning).

Invariant: an embedding batch is accepted only when it answers exactly the inputs sent (indices 0..n-1, each
once), from the model asked for, with vectors of one dimension whose components are finite and not all zero."""
import math
from types import SimpleNamespace

import pytest

from app.features.plan_generation.infrastructure.embedding_provider import (
    EmbeddingRequestError,
    OpenAIEmbeddingProvider,
)


def _adapter(rows, model="text-embedding-3-small"):
    class _Embeddings:
        async def create(self, **kwargs):
            return SimpleNamespace(data=[SimpleNamespace(index=i, embedding=v) for i, v in rows],
                                   usage=SimpleNamespace(prompt_tokens=4), model=model)

    return OpenAIEmbeddingProvider(model="text-embedding-3-small", client=SimpleNamespace(embeddings=_Embeddings()))


@pytest.mark.parametrize("rows,model", [
    ([(0, [1.0, 0.0]), (0, [0.0, 1.0])], "text-embedding-3-small"),          # duplicate index
    ([(0, [1.0, 0.0]), (2, [0.0, 1.0])], "text-embedding-3-small"),          # index outside the inputs
    ([(0, [1.0, 0.0]), (1, [0.0, 1.0])], "text-embedding-3-large"),          # another model answered
    ([(0, [1.0, 0.0]), (1, [0.0, 0.0])], "text-embedding-3-small"),          # zero vector
    ([(0, [1.0, 0.0]), (1, [math.nan, 1.0])], "text-embedding-3-small"),     # NaN component
    ([(0, [1.0, 0.0]), (1, [math.inf, 1.0])], "text-embedding-3-small"),     # infinite component
    ([(0, [1.0, 0.0]), (1, [0.0, 1.0, 0.5])], "text-embedding-3-small"),     # mixed dimensions
    ([(0, []), (1, [])], "text-embedding-3-small"),                          # empty vectors
], ids=["duplicate-index", "foreign-index", "other-model", "zero", "nan", "inf", "mixed-dims", "empty"])
async def test_an_invalid_embedding_response_is_refused(rows, model):
    with pytest.raises(EmbeddingRequestError):
        await _adapter(rows, model).embed_batch(["a", "b"])


async def test_a_valid_response_is_accepted_in_input_order():
    batch = await _adapter([(1, [0.0, 1.0]), (0, [1.0, 0.0])]).embed_batch(["a", "b"])
    assert batch.vectors == [[1.0, 0.0], [0.0, 1.0]] and batch.model == "text-embedding-3-small"
