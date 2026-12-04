"""A condition PubMed cannot read must return NOTHING, never a generic pack.

THE DEFECT THIS PINS — REPRODUCED AGAINST LIVE NCBI
---------------------------------------------------
MyRehab is an Uzbek/Russian-first platform, so `patient.diagnosis` is normally
written in Uzbek Cyrillic. Measured live 2026-07-27 against the real NCBI API,
through the real `build_evidence_retriever`:

    condition                              articles  PMIDs
    "Ишемик инсульт, ... гемипарез"  (uz)     10      27539507, 34397403, ...
    "Хроническая обструктивная ..."  (ru)     10      IDENTICAL
    "зжщхэюя ъьы"              (keyboard mash) 10     IDENTICAL
    ""                              (empty)    0      -
    "Ischemic stroke spastic hemiparesis"     10      ZERO OVERLAP with the above

Three completely different inputs — one of them literal gibberish — returned the
BYTE-IDENTICAL pack. PubMed's term mapping discards the Cyrillic tokens, so the
query collapses to the bare domain term (`_DOMAIN_INTERVENTION["exercise"] ==
"rehabilitation"`) and NCBI happily returns ten generic rehabilitation reviews:
ACL reconstruction, lateral epicondylitis, Down syndrome, ankle sprain, distal
radius fracture, rotator cuff repair, dyspareunia. For a stroke patient.

WHY THIS IS WORSE THAN RETRIEVING NOTHING
-----------------------------------------
The plan then reports `evidence_retrieved=10` and looks perfectly healthy. It is
a silent degraded tier: no error, no empty list, no log — just the wrong
evidence. Measured on production plans, 4 AI-invented exercises were actively
grounded through `_repair_invented_grounding` against that generic pack, and the
`evidence_retrieval_empty` flag that exists precisely to mark a degraded
generation never fired, because the list was not empty.

Uzbek LATIN does NOT degrade: PubMed ANDs the unmatched Latin words and returns
0 — an honest zero. So the failure is specific to a condition carrying no
Latin-alphabetic token, which is exactly what this guard tests for. The rule is
STRUCTURAL and carries no clinical knowledge: it cannot name a disease, a drug or
a body region, matching the charter the surrounding normaliser already follows.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.infrastructure.evidence_retriever import (
    has_searchable_terms,
)


# ── the guard itself ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "condition",
    [
        "Ишемик инсульт, чап томонлама спастик гемипарез",
        "Хроническая обструктивная болезнь лёгких",
        "зжщхэюя ъьы",
        "инсульт",
        "",
        "   ",
        "3-4 балл",  # digits + Cyrillic only
    ],
)
def test_a_condition_pubmed_cannot_read_is_not_searchable(condition):
    """Each of these produced the identical generic pack live, or nothing."""
    assert has_searchable_terms(condition) is False


@pytest.mark.parametrize(
    "condition",
    [
        "Ischemic stroke spastic hemiparesis",
        "Chronic obstructive pulmonary disease",
        "COPD GOLD III",  # mixed: an Latin acronym is enough
        "Chap son suyagi sinishi",  # uz-Latin: PubMed returns an honest 0, not a pack
    ],
)
def test_a_condition_with_latin_terms_is_searchable(condition):
    """Must NOT over-block. Uzbek Latin is included deliberately: it returns an
    honest 0 from PubMed rather than a degraded pack, so blocking it would
    suppress a correct answer to fix a different bug."""
    assert has_searchable_terms(condition) is True


def test_a_single_letter_is_not_a_search_term():
    """A stray initial cannot carry a query; it would degrade the same way."""
    assert has_searchable_terms("a") is False
    assert has_searchable_terms("х a б") is False


def test_the_guard_carries_no_clinical_knowledge():
    """Pins the charter. A keyword->condition table here would be a hardcoded
    disease-specific rule, which this codebase forbids and which the
    `_specialties_for` removal already established as the wrong shape."""
    import inspect

    from app.features.plan_generation.infrastructure import evidence_retriever as er

    # The EXECUTABLE body only. The docstring cites the live measurement that
    # motivated the guard ("...for a stroke patient"), which is evidence, not
    # logic. Asserting on prose would forbid documenting the defect.
    import ast

    tree = ast.parse(inspect.getsource(er.has_searchable_terms).strip())
    fn = tree.body[0]
    if fn.body and isinstance(fn.body[0], ast.Expr) and isinstance(fn.body[0].value, ast.Constant):
        fn.body = fn.body[1:]  # drop the docstring
    body = ast.unparse(fn).lower()

    for clinical in ("stroke", "diabetes", "cardiac", "knee", "rehab", "инсульт"):
        assert clinical not in body, (
            f"the guard must be structural; its LOGIC names the clinical term {clinical!r}"
        )


# ── the retriever must honour it ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_the_retriever_returns_empty_for_an_unsearchable_condition(monkeypatch):
    """THE FIX, at the seam that matters: no NCBI call is made at all, so the
    generic pack can never be constructed."""
    from app.features.plan_generation.application.ports import EvidenceQuery
    from app.features.plan_generation.infrastructure.evidence_retriever import (
        PubMedEvidenceRetriever,
    )

    called = {"n": 0}

    async def boom(*a, **k):
        called["n"] += 1
        raise AssertionError("NCBI must not be queried for an unsearchable condition")

    r = PubMedEvidenceRetriever()
    monkeypatch.setattr(r, "_search_pubmed", boom, raising=False)

    out = await r.retrieve(EvidenceQuery(condition="Ишемик инсульт, гемипарез", domain="exercise"))
    assert out == []
    assert called["n"] == 0


@pytest.mark.asyncio
async def test_an_unsearchable_condition_is_not_reported_as_a_source_failure(monkeypatch):
    """It must be an honest EMPTY, not `EvidenceUnavailable`.

    The distinction is load-bearing: `EvidenceUnavailable` fails the plan closed
    on a registry miss. "We cannot search this condition" is a real, grounded
    answer of "nothing", and the use case already marks it with
    `evidence_retrieval_empty`. Turning it into a source failure would take a
    silent wrong answer and make it a hard outage instead of a correct zero.
    """
    from app.features.plan_generation.application.ports import EvidenceQuery
    from app.features.plan_generation.infrastructure.evidence_retriever import (
        EvidenceUnavailable,
        PubMedEvidenceRetriever,
    )

    r = PubMedEvidenceRetriever()
    try:
        out = await r.retrieve(EvidenceQuery(condition="инсульт", domain="exercise"))
    except EvidenceUnavailable:  # pragma: no cover - this is the failure being pinned
        pytest.fail("an unsearchable condition must be an honest [], not a source failure")
    assert out == []


# ── mixed script: the trap an "at least one Latin token" rule walks into ─────


@pytest.mark.parametrize(
    "condition",
    [
        "Церебрал фалаж, спастик диплегия, GMFCS II",  # measured: 10/10 generic overlap
        "Ишемик инсульт, Ashworth 2-3 балл",
        # This one was in the SEARCHABLE list in the first version of this file,
        # on the assumption that a Latin token could still carry the query. The
        # live measurement disproved it — corrected here rather than left as a
        # passing test encoding a wrong belief.
        "инсульт stroke",
        "ХОБЛ GOLD III, одышка",
        "Миокард инфаркти, NYHA III",
    ],
)
def test_a_mixed_script_condition_is_not_searchable(condition):
    """A Latin ACRONYM does not make a Cyrillic diagnosis searchable.

    Measured live 2026-07-27: "Церебрал фалаж, спастик диплегия, GMFCS II"
    passed an "at least one Latin token" rule, went to PubMed unchanged, and
    returned the generic pack with 10/10 PMID overlap. Clinical scales (GMFCS,
    Ashworth, NYHA, GOLD, ASIA) appear in Cyrillic charts constantly, so this is
    the common case, not the edge case.
    """
    assert has_searchable_terms(condition) is False
