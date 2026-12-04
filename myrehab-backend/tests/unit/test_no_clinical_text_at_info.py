"""No clinical query text reaches an INFO log (A-ISO-4)."""

from __future__ import annotations

import logging
import time

import numpy as np

from app.services import vector_evidence_search as search


async def test_a_guideline_search_never_logs_the_clinical_query(caplog, monkeypatch):
    query = "left knee replacement, warfarin 2.5 mg"
    monkeypatch.setattr(
        search,
        "_chunk_cache",
        {
            "vectors": np.array([[1.0, 0.0]]),
            "metadata": [{"chunk_id": "c1", "content_text": "guideline text", "specialty": None}],
            "loaded_at": time.time(),
        },
    )

    async def embedding(text):
        return np.array([1.0, 0.0])

    monkeypatch.setattr(search, "_get_embedding", embedding)
    monkeypatch.setattr(
        search, "_cosine_similarity_batch", lambda vector, vectors: np.array([0.99])
    )
    caplog.set_level(logging.INFO)
    results = await search.search_guideline_chunks(object(), query, similarity_threshold=0.1)
    assert results and results[0]["chunk_id"] == "c1"
    assert "warfarin" not in caplog.text and "knee" not in caplog.text
