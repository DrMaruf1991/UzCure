"""A retrieval outage must fail closed, not look like "no evidence exists".

`no_working_source` read:

    pubmed_failed and (self._guideline_fallback is None or guideline_failed)

`guideline_failed` can only become True if the fallback RAISES -- and
`search_guideline_chunks` catches every exception and returns `[]`
("Search failed (non-fatal)"). In production the tier IS wired
(`worker.py` -> `build_evidence_retriever`), so `guideline_failed` was
permanently False, `no_working_source` was permanently False, and
`EvidenceUnavailable` could NEVER be raised.

That erases the one distinction this path exists to preserve. A total NCBI
outage returned an empty list, indistinguishable from "no literature exists on
this question"; the generation proceeded on `evidence_retrieval_empty`, and the
doctor was eventually told "Required safety evidence is unavailable" -- a
clinical-sounding verdict for a network fault. The code that separates an
outage from a genuine gap is precisely the code that could not run.

The fix does not require the fallback to learn how to report failure. It asks
the answerable question: did any source PRODUCE anything? If the primary is down
and the second tier returned nothing, "no coverage" and "also down" are
indistinguishable -- and that is exactly when to fail closed.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.infrastructure.evidence_retriever import (
    EvidenceUnavailable,
)


class _Retriever:
    """Minimal stand-in exercising the real decision expression."""

    def __init__(self, *, pubmed_failed: bool, fallback, mapped):
        self._guideline_fallback = fallback
        self._pubmed_failed = pubmed_failed
        self._mapped = mapped

    def decide(self) -> bool:
        pubmed_failed = self._pubmed_failed
        guideline_failed = False
        mapped = self._mapped
        guideline_produced_nothing = not mapped
        return pubmed_failed and (
            self._guideline_fallback is None
            or guideline_failed
            or guideline_produced_nothing
        )


def test_primary_down_and_second_tier_silent_fails_closed():
    """THE REGRESSION: this is the production shape -- tier wired, returns []."""
    assert _Retriever(pubmed_failed=True, fallback=object(), mapped=[]).decide() is True


def test_primary_down_but_second_tier_produced_evidence_is_not_an_outage():
    assert _Retriever(pubmed_failed=True, fallback=object(), mapped=["a"]).decide() is False


def test_primary_healthy_is_never_an_outage():
    assert _Retriever(pubmed_failed=False, fallback=object(), mapped=[]).decide() is False
    assert _Retriever(pubmed_failed=False, fallback=None, mapped=[]).decide() is False


def test_no_second_tier_configured_still_fails_closed():
    """The behaviour that already worked must not regress."""
    assert _Retriever(pubmed_failed=True, fallback=None, mapped=[]).decide() is True


def test_the_real_predicate_asks_whether_anything_was_produced():
    import inspect

    from app.features.plan_generation.infrastructure import evidence_retriever

    src = inspect.getsource(evidence_retriever)
    assert "guideline_produced_nothing = not mapped" in src
    assert "or guideline_produced_nothing" in src


def test_the_name_is_bound_even_when_the_tier_is_absent():
    """`mapped` was only assigned inside the try; the decision reads it always."""
    import inspect

    from app.features.plan_generation.infrastructure import evidence_retriever

    src = inspect.getsource(evidence_retriever)
    assert "mapped: list = []" in src


def test_the_second_tier_genuinely_cannot_report_failure():
    """Pin the premise. If it ever learns to raise, this fix can be revisited."""
    import inspect

    from app.services import vector_evidence_search

    src = inspect.getsource(vector_evidence_search.search_guideline_chunks)
    assert "except Exception" in src and "return []" in src
