"""The invariants hold at volume, not just on the examples someone chose.

A handful of cases can show a property holds; only a sweep can show it does not
break at the tail. This runs the three layers over a seeded synthetic corpus
across six case shapes, four delivered languages and case lengths from 120 to
5,000 words, and asserts what must be true of EVERY generation.

The corpus is invented, the provider is the schema double, and the run costs
nothing. It says nothing about clinical quality and must never be read as if it
did.

The count here is deliberately smaller than the full sweep, because this runs on
every commit. The full 1,200-case run is:

    python -m tests.bench.corpus_sweep --per-seed 400
"""

from __future__ import annotations

import asyncio

import pytest

from tests.bench.corpus import LANGUAGES, generate
from tests.bench.corpus_sweep import check, run_one

SEEDS = (101, 202, 303)
PER_SEED = 24


def _sweep(seed: int, count: int):
    cases = generate(seed, count)

    async def run_all():
        rows = []
        for index in range(0, len(cases), 12):
            rows.extend(await asyncio.gather(*(run_one(c) for c in cases[index : index + 12])))
        return rows

    return asyncio.run(run_all())


@pytest.mark.parametrize("seed", SEEDS)
def test_every_case_in_the_seeded_corpus_holds_the_invariants(seed):
    rows = _sweep(seed, PER_SEED)
    assert len(rows) == PER_SEED
    problems = check(rows)
    assert problems == [], problems[:10]


@pytest.mark.parametrize("seed", SEEDS)
def test_every_case_takes_exactly_three_layers(seed):
    for row in _sweep(seed, PER_SEED):
        assert len(row["layers"]) == 3, row["case_id"]


def test_the_corpus_covers_every_language_and_shape():
    rows = _sweep(101, PER_SEED)
    assert {row["language"] for row in rows} == set(LANGUAGES)
    assert len({row["shape"] for row in rows}) == 6


def test_the_same_seed_gives_the_same_corpus():
    """Two runs are only comparable if they ran the same cases."""
    first = [case.text for case in generate(101, 40)]
    second = [case.text for case in generate(101, 40)]
    third = [case.text for case in generate(202, 40)]
    assert first == second
    assert first != third


def test_a_longer_case_is_recognised_as_longer():
    rows = _sweep(101, PER_SEED)
    long_cases = [row for row in rows if row["words"] >= 1000]
    assert long_cases, "the corpus should contain long cases at this size"
    for row in long_cases:
        assert "long_case" in row["drivers"], row["case_id"]
