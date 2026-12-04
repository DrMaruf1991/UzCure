"""A stored vector is read WITH the content hash it was embedded from (IA-05).

Retrieval compares that hash with the registry row's current one to refuse a
stale vector. Read through two statements (vectors(), then stored_hashes()),
a refresh committing between them paired an old vector with its new hash and
the stale vector passed as current.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.infrastructure.registry_retrieval import RegistryRetrievalService


class _Interleaved:
    """Two-read answers as a refresh between them would leave them; the one-read
    snapshot is what the table held at one instant."""

    def __init__(self):
        self.calls: list[str] = []

    def vectors(self, *, model, version):
        self.calls.append("vectors")
        return {"EX_1": [1.0, 0.0]}  # embedded from the OLD text

    def stored_hashes(self, *, model, version):
        self.calls.append("stored_hashes")
        return {"EX_1": "new-hash"}  # the refresh already committed

    def snapshot(self, *, model, version):
        self.calls.append("snapshot")
        return {"EX_1": [1.0, 0.0]}, {"EX_1": "old-hash"}


async def _sync(fn):
    return fn()


def test_retrieval_reads_vector_and_hash_in_one_snapshot():
    store = _Interleaved()
    service = RegistryRetrievalService(rows=object(), top_k=3, vectors=store, run_sync=_sync)
    # R14 port: the process path is _process_current(model, expected); the IA-05 invariant is unchanged.
    # A2 (2026-10-13): the same read also states how many rows have any vector (the partition's base).
    current, vectors, present = service._process_current("model-x", {"EX_1": "new-hash"})
    assert store.calls == ["snapshot"], "vector and hash were read in separate statements"
    assert current == [], "an old vector was paired with the new document hash"
    assert vectors == {"EX_1": [1.0, 0.0]}
    assert present == 1, "the old vector is present (stale), counted from the same snapshot"
    assert service._process_current("model-x", {"EX_1": "old-hash"})[0] == ["EX_1"]


def test_an_adapter_without_a_snapshot_keeps_its_two_reads():
    class _Old:
        def vectors(self, *, model, version):
            return {"EX_1": [1.0]}

        def stored_hashes(self, *, model, version):
            return {"EX_1": "h"}

    service = RegistryRetrievalService(rows=object(), top_k=3, vectors=_Old(), run_sync=_sync)
    assert service._process_current("m", {"EX_1": "h"}) == (["EX_1"], {"EX_1": [1.0]}, 1)
