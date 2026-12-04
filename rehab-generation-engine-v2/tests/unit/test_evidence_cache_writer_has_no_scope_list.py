"""SPEC-X10: the evidence cache writer carries no clinical-domain scope list.

`_UNSCOPED_INTERVENTIONS` (drug interaction, dietary supplement, diet therapy, clinical practice
    guideline) decided, through `rehab_scope_for`, whether `ingest_from_pubmed` welded
    "(rehabilitation OR physical therapy) AND" onto a search. It existed so the writer would use the scope
    the reader searches under, because the scope is not part of the cache key. The reader no longer scopes
    anything: `evidence_retriever._search_pubmed` passes `restrict_to_rehab=False` for every question. So
    the list was both a forbidden clinical-domain table and wrong: every intervention outside the four was
    written rehabilitation-scoped onto a key the reader reads unscoped. The writer now defaults to the
    reader's scope, unscoped, with no list. The one other user, migration v1101, states its own frozen terms
    (tests/migrations/test_v1101_retires_exactly_what_it_retired.py).
"""
from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

import pytest

import app.services.cached_evidence_store as store


def test_the_scope_list_is_gone():
    for name in ("_UNSCOPED_INTERVENTIONS", "rehab_scope_for", "retire_wrong_scope_rows"):
        assert not hasattr(store, name), name


def test_the_reader_searches_every_question_unscoped():
    from app.features.plan_generation.infrastructure import evidence_retriever

    source = inspect.getsource(evidence_retriever)
    assert "restrict_to_rehab=False" in source
    assert "restrict_to_rehab=True" not in source


@pytest.mark.parametrize("intervention", ["exercise therapy", "rehabilitation", "drug interaction"])
def test_the_writer_retains_unscoped_default_but_requires_service_authority(monkeypatch, intervention):
    seen = {}

    class FakePubMed:
        async def search(self, condition, intervention, *, restrict_to_rehab):
            seen["restrict_to_rehab"] = restrict_to_rehab
            return [], SimpleNamespace(source="pubmed")

    import app.services.rehab.pubmed_service as pubmed_service

    monkeypatch.setattr(pubmed_service, "PubMedService", FakePubMed)

    async def run_inline(fn):
        return {"level": "C", "results": 0}

    monkeypatch.setattr(store, "db_in_thread", run_inline)
    asyncio.run(store.ingest_from_pubmed(SimpleNamespace(), "knee pain", intervention))
    assert inspect.signature(store.ingest_from_pubmed).parameters["restrict_to_rehab"].default is False
    assert seen == {}, "A scope preference cannot substitute for source authority"


def test_an_explicit_scope_cannot_supply_missing_service_authority(monkeypatch):
    seen = {}

    class FakePubMed:
        async def search(self, condition, intervention, *, restrict_to_rehab):
            seen["restrict_to_rehab"] = restrict_to_rehab
            return [], SimpleNamespace(source="pubmed")

    import app.services.rehab.pubmed_service as pubmed_service

    monkeypatch.setattr(pubmed_service, "PubMedService", FakePubMed)

    async def run_inline(fn):
        return {"level": "C", "results": 0}

    monkeypatch.setattr(store, "db_in_thread", run_inline)
    asyncio.run(store.ingest_from_pubmed(SimpleNamespace(), "knee pain", "exercise", restrict_to_rehab=True))
    assert seen == {}, "Explicit scope still cannot authorize provider dispatch"
