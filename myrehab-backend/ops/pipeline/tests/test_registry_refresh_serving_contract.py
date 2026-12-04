"""Portable serving-contract regressions; no network, captured registry, or workstation paths."""
import asyncio
import math
from types import SimpleNamespace

import pytest

from app.features.plan_generation.infrastructure import registry_vector_store as vs
from app.features.plan_generation.infrastructure.embedding_provider import (
    EmbeddingInputContract, EmbeddingRequestError, LocalServerEmbeddingProvider,
)
from app.features.plan_generation.infrastructure.registry_search_document import RegistrySearchRow, search_document


class Store:
    def __init__(self):
        self.rows = {}

    def stored_hashes(self, *, model):
        return {k: v[0] for k, v in self.rows.items()}

    def upsert(self, items, *, model):
        self.rows.update({key: (digest, vector) for key, digest, vector in items})


class Provider:
    model = "contract-test"

    def __init__(self, *, limit=32, batch=2, fail=None, clock=None):
        self.limit, self.batch, self.fail, self.clock = limit, batch, fail, clock
        self.calls = []
        self.measured = 0

    async def input_contract(self, *, purpose):
        async def count(texts):
            self.measured += 1
            if self.clock is not None:
                self.clock.now += 100
            return [len(t.split()) + 3 for t in texts]  # passage prefix and special tokens
        return EmbeddingInputContract(model=self.model, max_input_tokens=self.limit,
            source="test", count=count, tokenizer="server", auto_truncate=False,
            max_batch_inputs=self.batch, max_batch_tokens=self.limit * self.batch,
            served_model=self.model)

    async def embed(self, texts, *, purpose):
        self.calls.append(list(texts))
        assert len(texts) <= self.batch
        assert all(len(t.split()) + 3 <= self.limit for t in texts)
        if self.fail == len(self.calls):
            raise EmbeddingRequestError("controlled failure")
        return [[2.0, 0.0] for _ in texts]


def run(rows, store, provider, **kwargs):
    return asyncio.run(vs.refresh_registry_embeddings(rows, store=store, provider=provider, **kwargs))


def test_source_preserving_windows_and_ordinary_cache_identity():
    rows = [RegistrySearchRow("a", "ordinary"), RegistrySearchRow("b", "long",
        instruction_en=" ".join(f"word{i}" for i in range(100)))]
    store, provider = Store(), Provider()
    report = run(rows, store, provider)
    sent = [t for call in provider.calls for t in call]
    assert sent[0] == search_document(rows[0])
    assert " ".join(sent[1:]) == " ".join(search_document(rows[1]).split())
    assert store.rows["a"][1] == [2.0, 0.0]
    assert store.rows["b"][1] == pytest.approx([1.0, 0.0])
    assert report.embedded == 2 and report.windowed_rows == 1
    assert report.requests == len(provider.calls)
    assert run(rows, store, provider).requests == 0


def test_pooling_weights_bind_each_window_without_changing_singletons():
    assert vs._aggregate_window_vectors([[2., 0.], [0., 3.]], [3, 4]) == pytest.approx([.6, .8])
    assert vs._aggregate_window_vectors([[2., 0.]], [3]) == [2., 0.]


@pytest.mark.parametrize("vectors,weights", [
    ([[0., 0.]], [1]), ([[math.nan, 0.]], [1]), ([[math.inf, 0.]], [1]),
    ([[True, 0.]], [1]), ([[1., 0.], [-1., 0.]], [1, 1]),
    ([[1., 0.]], []), ([[1., 0.]], [0]), ([[1., 0.]], [True]),
    ([[1., 0.], [1.]], [1, 1]),
])
def test_invalid_vectors_and_weight_bindings_fail_closed(vectors, weights):
    with pytest.raises(RuntimeError):
        vs._aggregate_window_vectors(vectors, weights)


@pytest.mark.parametrize("expired_before", [True, False])
def test_expired_deadline_before_dispatch_including_during_measurement(monkeypatch, expired_before):
    clock = SimpleNamespace(now=1000.)
    monkeypatch.setattr(vs, "time", SimpleNamespace(monotonic=lambda: clock.now))
    store, provider = Store(), Provider(clock=clock)
    report = run([RegistrySearchRow("a", "ordinary")], store, provider,
                 deadline=999. if expired_before else 1001.)
    assert report.deferred_by_deadline == 1
    assert not provider.calls and not store.rows
    assert provider.measured == (0 if expired_before else 1)


@pytest.mark.parametrize("failure", [False, True])
def test_incomplete_multi_request_row_never_becomes_current(failure):
    row = RegistrySearchRow("a", "long", instruction_en=" ".join(f"word{i}" for i in range(100)))
    store, provider = Store(), Provider(batch=1, fail=2 if failure else None)
    if failure:
        with pytest.raises(EmbeddingRequestError):
            run([row], store, provider)
    else:
        assert run([row], store, provider, max_requests=1).deferred_by_request_cap == 1
    assert not store.rows
    assert run([row], store, Provider(batch=1)).embedded == 1


def test_actual_local_adapter_zero_neighbor_is_rejected_without_losing_previous_group():
    class Client:
        def __init__(self):
            self.embeddings = self
            self.calls = 0

        async def create(self, **kwargs):
            self.calls += 1
            values = [[2., 0.], [0., 3.]] if self.calls == 1 else [[1., 0.], [0., 0.]]
            return SimpleNamespace(data=[SimpleNamespace(index=i, embedding=v) for i, v in enumerate(values)], usage=None)

    local = LocalServerEmbeddingProvider(model="contract-test", client=Client())

    class Adapter(Provider):
        async def embed(self, texts, *, purpose):
            return (await local.embed_batch(texts)).vectors

    store = Store()
    with pytest.raises(RuntimeError, match="zero"):
        run([RegistrySearchRow(str(i), "ordinary") for i in range(4)], store, Adapter())
    assert set(store.rows) == {"0", "1"}
    assert [v[1] for v in store.rows.values()] == [[2., 0.], [0., 3.]]
