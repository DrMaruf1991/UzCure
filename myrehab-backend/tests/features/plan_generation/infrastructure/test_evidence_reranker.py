"""Deterministic evidence-strength reranker.

The evidence pack reaches the LLM in PubMed *relevance* order, which is not the
same as evidence *strength*. rerank_evidence_by_strength reorders it strongest
first using the GRADE signals the pipeline already computes — meta-analysis /
systematic review > RCT > guideline > unclassified — with recency then PMID as
deterministic tiebreakers, so the LLM grounds on the strongest available evidence
and the order is reproducible (stable audit ids).
"""

from __future__ import annotations

import random

from app.features.plan_generation.application.ports import EvidenceArticle
from app.features.plan_generation.infrastructure.evidence_retriever import (
    _MAX_EVIDENCE_FOR_PROMPT,
    _evidence_tier,
    rerank_evidence_by_strength,
)


def _article(
    pmid: str,
    year: str = "2020",
    *,
    sr: bool = False,
    rct: bool = False,
    ma: bool = False,
    gl: bool = False,
) -> EvidenceArticle:
    return EvidenceArticle(
        pmid=pmid,
        title="t",
        journal="j",
        year=year,
        url="u",
        is_systematic_review=sr,
        is_rct=rct,
        is_meta_analysis=ma,
        is_guideline=gl,
    )


# ── tier mapping ───────────────────────────────────────────────────────────


def test_meta_analysis_and_sr_are_top_tier():
    assert _evidence_tier(_article("1", ma=True)) == 0
    assert _evidence_tier(_article("1", sr=True)) == 0


def test_rct_below_guideline_below_unclassified():
    assert _evidence_tier(_article("1", rct=True)) == 1
    assert _evidence_tier(_article("1", gl=True)) == 2
    assert _evidence_tier(_article("1")) == 3


def test_strongest_type_wins_when_multiple_flags():
    # meta-analysis + RCT -> top tier (strongest applicable)
    assert _evidence_tier(_article("1", ma=True, rct=True)) == 0


# ── ordering ───────────────────────────────────────────────────────────────


def test_meta_analysis_lifted_above_relevance_first_rct():
    # PubMed relevance order puts the RCT first; rerank must surface the MA.
    pack = [
        _article("100", year="2019", rct=True),
        _article("200", year="2021"),
        _article("300", year="2018", ma=True),
    ]
    out = rerank_evidence_by_strength(pack)
    assert [a.pmid for a in out] == ["300", "100", "200"]


def test_recency_breaks_ties_within_tier():
    pack = [_article("10", year="2015", ma=True), _article("20", year="2022", ma=True)]
    out = rerank_evidence_by_strength(pack)
    assert [a.pmid for a in out] == ["20", "10"]


def test_pmid_is_final_stable_tiebreak():
    pack = [_article("999", year="2020", rct=True), _article("111", year="2020", rct=True)]
    out = rerank_evidence_by_strength(pack)
    assert [a.pmid for a in out] == ["111", "999"]


# ── determinism + purity ───────────────────────────────────────────────────


def test_deterministic_across_shuffles():
    base = [
        _article("1", year="2020", ma=True),
        _article("2", year="2021", rct=True),
        _article("3", year="2019", gl=True),
        _article("4", year="2022"),
        _article("5", year="2017", sr=True),
    ]
    canonical = [a.pmid for a in rerank_evidence_by_strength(base)]
    for _ in range(25):
        shuffled = base[:]
        random.shuffle(shuffled)
        assert [a.pmid for a in rerank_evidence_by_strength(shuffled)] == canonical


def test_input_not_mutated():
    pack = [_article("100", rct=True), _article("200", ma=True)]
    before = [a.pmid for a in pack]
    rerank_evidence_by_strength(pack)
    assert [a.pmid for a in pack] == before


# ── edge cases ─────────────────────────────────────────────────────────────


def test_empty_and_singleton_unchanged():
    assert rerank_evidence_by_strength([]) == []
    one = [_article("7")]
    assert [a.pmid for a in rerank_evidence_by_strength(one)] == ["7"]


def test_malformed_year_sorts_last_within_tier():
    pack = [_article("1", year="", ma=True), _article("2", year="2020", ma=True)]
    out = rerank_evidence_by_strength(pack)
    assert out[0].pmid == "2"


# ── top-N cap (composes with reranking) ────────────────────────────────────


def test_default_cap_is_twelve():
    assert _MAX_EVIDENCE_FOR_PROMPT == 12


def test_oversized_pack_capped_to_default():
    # 30 RCTs -> capped to 12 strongest-ordered.
    pack = [_article(str(1000 + i), year=str(2000 + i), rct=True) for i in range(30)]
    out = rerank_evidence_by_strength(pack)
    assert len(out) == 12


def test_cap_keeps_strongest_drops_weakest():
    # 28 RCTs plus 2 meta-analyses that would lose on relevance/recency but win on
    # tier. After rerank+cap the meta-analyses must survive; only weak RCTs drop.
    pack = [_article(str(1000 + i), year=str(2000 + i), rct=True) for i in range(28)]
    pack.append(_article("9001", year="2001", ma=True))
    pack.append(_article("9002", year="2002", ma=True))
    out = rerank_evidence_by_strength(pack)
    kept = {a.pmid for a in out}
    assert len(out) == 12
    assert "9001" in kept and "9002" in kept  # tier beats relevance
    assert out[0].pmid in {"9001", "9002"} and out[1].pmid in {"9001", "9002"}


def test_under_cap_pack_unchanged_size():
    pack = [_article(str(i), rct=True) for i in range(5)]
    assert len(rerank_evidence_by_strength(pack)) == 5


def test_explicit_top_n_override():
    pack = [_article(str(i), rct=True) for i in range(30)]
    assert len(rerank_evidence_by_strength(pack, top_n=3)) == 3


def test_cap_disabled_with_none_or_zero():
    pack = [_article(str(i), rct=True) for i in range(30)]
    assert len(rerank_evidence_by_strength(pack, top_n=None)) == 30
    assert len(rerank_evidence_by_strength(pack, top_n=0)) == 30


def test_deterministic_with_cap_across_shuffles():
    pack = [_article(str(1000 + i), year=str(2000 + i), rct=True) for i in range(30)]
    pack[10] = _article("9001", year="2001", ma=True)
    pack[20] = _article("9002", year="2003", sr=True)
    canonical = [a.pmid for a in rerank_evidence_by_strength(pack)]
    assert len(canonical) == 12
    for _ in range(20):
        shuffled = pack[:]
        random.shuffle(shuffled)
        assert [a.pmid for a in rerank_evidence_by_strength(shuffled)] == canonical
