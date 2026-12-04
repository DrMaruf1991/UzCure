"""Independent evidence searches are not awaited one at a time.

Runtime audit, 2026-09-06, twelve jobs: 82 retrievals, mean 13.9 s per job and
up to 25.8 s, each issued and awaited in turn. The queries are planned together
by layer 1 and depend on nothing but themselves, so the wait was the sum of the
searches rather than the slowest of them.

These tests hold the concurrency and, more importantly, hold what must not
change with it: the pack's order and its de-duplication. The pack is sent to
the author and to the verifier, so a pack that reordered itself with the
weather would change two prompts for no clinical reason.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application import candidate_pipeline as cp


def _Article(pmid: str, query_ids: tuple[str, ...]):
    """A real EvidenceArticle, so the de-duplication path behaves as it does live."""
    from dataclasses import fields as dataclass_fields

    from app.features.plan_generation.application.ports import EvidenceArticle

    values: dict[str, object] = {}
    for f in dataclass_fields(EvidenceArticle):
        annotation = str(f.type)
        if "tuple" in annotation or "list" in annotation:
            values[f.name] = ()
        elif "dict" in annotation or "Mapping" in annotation:
            values[f.name] = {}
        elif "int" in annotation:
            values[f.name] = 0
        elif "float" in annotation:
            values[f.name] = 0.0
        elif "bool" in annotation:
            values[f.name] = False
        else:
            values[f.name] = ""
    values["pmid"] = pmid
    values["query_ids"] = tuple(query_ids)
    return EvidenceArticle(**values)


class _Retriever:
    """Records concurrency and answers after a beat."""

    def __init__(self, answers: dict[str, list[_Article]], delay: float = 0.05) -> None:
        self.answers = answers
        self.delay = delay
        self.in_flight = 0
        self.peak = 0
        self.order: list[str] = []

    async def retrieve(self, query):
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        self.order.append(query.query_id)
        try:
            await asyncio.sleep(self.delay)
            return self.answers.get(query.query_id, [])
        finally:
            self.in_flight -= 1


def _pipeline(retriever: _Retriever) -> cp.CandidatePipeline:
    pipeline = cp.CandidatePipeline.__new__(cp.CandidatePipeline)
    pipeline._evidence = retriever
    return pipeline


# SIX DISTINCT QUESTIONS. This read
# `{"query_id": f"q{i}", "condition": "c", "domain": "exercise"}` — six copies of
# ONE question wearing six ids — and asserted six searches, which is the waste
# `retrieval_group_key` now removes rather than a property worth holding. Every
# test below is about concurrency, order and de-duplication across DIFFERENT
# questions, so the fixture now provides different questions.
QUERIES = [
    {"query_id": f"q{i}", "condition": "c", "domain": "exercise", "intervention": name}
    for i, name in enumerate(
        ("gait training", "resistance exercise", "balance training",
         "range of motion exercise", "stair training", "aerobic conditioning")
    )
]


@pytest.mark.asyncio
async def test_one_question_planned_six_times_is_one_search():
    """The shape this file's fixture used to have, held as the property it
    actually demonstrates. Layer 1 writes the same clinical question several
    times; the network is asked once (jobs 9294000b and 678e7d78: 12 planned
    questions, 8 and 10 distinct strings, every one issued three times)."""
    repeated = [{"query_id": f"q{i}", "condition": "c", "domain": "exercise"} for i in range(6)]
    retriever = _Retriever({"q0": [_Article("1", ("q0",))]})
    pack = await _pipeline(retriever)._retrieve(repeated)
    assert len(retriever.order) == 1
    assert [a.pmid for a in pack] == ["1"]
    assert set(pack[0].query_ids) == {f"q{i}" for i in range(6)}


@pytest.mark.asyncio
async def test_the_searches_run_concurrently():
    retriever = _Retriever({q["query_id"]: [_Article(f"1000000{i}", (q["query_id"],))] for i, q in enumerate(QUERIES)})
    await _pipeline(retriever)._retrieve(QUERIES)
    assert retriever.peak > 1, "the searches were awaited one at a time"
    assert retriever.peak <= cp.CandidatePipeline._RETRIEVAL_CONCURRENCY


@pytest.mark.asyncio
async def test_the_pack_keeps_the_order_the_queries_were_planned_in():
    """Slowest first: the pack must not reorder itself with the weather."""

    class Staggered(_Retriever):
        async def retrieve(self, query):
            await asyncio.sleep(0.2 if query.query_id == "q0" else 0.01)
            return self.answers.get(query.query_id, [])

    answers = {q["query_id"]: [_Article(f"2000000{i}", (q["query_id"],))] for i, q in enumerate(QUERIES)}
    pack = await _pipeline(Staggered(answers))._retrieve(QUERIES)
    assert [a.pmid for a in pack] == [f"2000000{i}" for i in range(len(QUERIES))]


@pytest.mark.asyncio
async def test_a_passage_found_by_two_queries_appears_once_carrying_both():
    shared = "30000001"
    answers = {
        "q0": [_Article(shared, ("q0",))],
        "q1": [_Article(shared, ("q1",))],
        "q2": [_Article("30000002", ("q2",))],
    }
    # THREE DIFFERENT questions, two of which happen to return the same paper.
    # That is the case de-duplication exists for; three copies of one question
    # are now one search and never reach it.
    queries = [
        {"query_id": k, "condition": "c", "domain": "exercise", "intervention": i}
        for k, i in (("q0", "gait training"), ("q1", "balance training"), ("q2", "stair training"))
    ]
    pack = await _pipeline(_Retriever(answers))._retrieve(queries)
    assert [a.pmid for a in pack] == [shared, "30000002"]
    assert set(pack[0].query_ids) == {"q0", "q1"}


@pytest.mark.asyncio
async def test_no_queries_is_no_searches():
    retriever = _Retriever({})
    assert await _pipeline(retriever)._retrieve([]) == []
    assert retriever.order == []
