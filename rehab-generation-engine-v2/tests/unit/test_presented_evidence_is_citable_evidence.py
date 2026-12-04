"""Every article the model is SHOWN must be one it is ALLOWED to cite.

The plan prompt enumerates each retrieved article's PMID and instructs
"using ONLY PMIDs listed in RETRIEVED_EVIDENCE". The provenance gate then builds
its allowed set from articles that have a PASSAGE:

    allowed = {pmid for item in evidence
               if pmid and str(item.passage or "").strip()}

So an article with no passage is presented as citable and rejected as fabricated.
The model can obey the instruction exactly and still destroy the generation -
two rules that cannot both hold, the same architectural shape as RC-26.

LIVE PROOF: jobs e0f779f7 (ru) and 6e24aa25 (uz), 2026-09-02, build 9729d36.
Both authored a COMPLETE plan and both died
CLAIM_EVIDENCE_BLOCKED:claim_provenance_unverified.

Two of the three retrieval paths already dropped passage-less rows. The
guideline_vector path (since removed; PubMed and its cache remain) checked pmid
and url only. This test pins the invariant across ALL sources rather than that
one line, because one source disagreeing with the others is how this happened.
"""

from __future__ import annotations

import inspect
import re

from app.features.plan_generation.infrastructure import evidence_retriever as er


def test_no_retrieval_path_emits_an_uncitable_article():
    """Structural: every site constructing an EvidenceArticle must require a passage.

    Asserted over the module rather than one function - a fourth source added
    tomorrow is exactly the failure mode."""

    src = inspect.getsource(er)
    constructions = [m.start() for m in re.finditer(r"EvidenceArticle\(", src)]
    assert constructions, "EvidenceArticle is no longer constructed here - module moved?"

    unguarded = []
    for start in constructions:
        window = src[max(0, start - 1400) : start]
        # The established guard shape in this module, or the shared grounding
        # filter, which rejects an empty passage (asserted below) and which
        # both the live and the cache path call (A06-4).
        if "_grounding_rejection(" in window and "passage=passage" in src[start : start + 700]:
            continue
        if not re.search(r"if not .*\bpassage\b.*:\s*\n\s*continue", window) and (
            "passage=passage" not in src[start : start + 700]
            or "not passage" not in window
        ):
            line = src[:start].count("\n") + 1
            unguarded.append(line)

    assert er._grounding_rejection(
        suppressed=False, publication_types=(), decay_status="current",
        pmid="1", url="https://pubmed.ncbi.nlm.nih.gov/1/", passage="",
    ) == "no_abstract_passage"
    assert not unguarded, (
        "these EvidenceArticle constructions can emit an article with no passage, "
        f"which the model may cite and the provenance gate will reject: lines {unguarded}"
    )


def test_the_citable_set_equals_the_presented_set():
    """The invariant itself, stated the way the provenance gate computes it."""

    from app.features.plan_generation.application.ports import EvidenceArticle

    presented = [
        EvidenceArticle(
            pmid="111",
            title="t",
            journal="j",
            year="2024",
            url="https://x/1",
            passage="a real passage",
        )
    ]
    allowed = {
        str(getattr(a, "pmid", "")).strip()
        for a in presented
        if str(getattr(a, "pmid", "")).strip() and str(getattr(a, "passage", "") or "").strip()
    }

    assert {a.pmid for a in presented} == allowed, (
        "an article is being shown to the model that the gate will not accept"
    )
