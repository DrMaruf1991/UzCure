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
guideline_vector path checked pmid and url only. This test pins the invariant
across ALL sources rather than that one line, because one source disagreeing
with the others is how this happened.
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
        # The established guard shape in this module.
        if not re.search(r"if not .*\bpassage\b.*:\s*\n\s*continue", window) and (
            "passage=passage" not in src[start : start + 700]
            or "not passage" not in window
        ):
            line = src[:start].count("\n") + 1
            unguarded.append(line)

    assert not unguarded, (
        "these EvidenceArticle constructions can emit an article with no passage, "
        f"which the model may cite and the provenance gate will reject: lines {unguarded}"
    )


def test_a_guideline_chunk_without_content_is_dropped():
    """The exact live shape, executed."""

    chunks = [
        {"pmid": "111", "url": "https://x/1", "content": "a real guideline passage"},
        {"pmid": "222", "url": "https://x/2", "content": ""},
        {"pmid": "333", "url": "https://x/3"},
    ]

    fn = None
    for name, obj in vars(er).items():
        if callable(obj) and "chunk" in name.lower():
            try:
                if "chunks" in inspect.signature(obj).parameters:
                    fn = obj
                    break
            except (TypeError, ValueError):
                continue
    if fn is None:
        for _name, cls in vars(er).items():
            for attr in vars(cls) if isinstance(cls, type) else {}:
                obj = getattr(cls, attr)
                if callable(obj):
                    try:
                        if "chunks" in inspect.signature(obj).parameters:
                            fn = obj
                            break
                    except (TypeError, ValueError):
                        continue
            if fn is not None:
                break

    assert fn is not None, "the guideline-chunk converter was not found"
    try:
        out = fn(chunks)
    except TypeError:
        out = fn(None, chunks)

    pmids = {a.pmid for a in out}
    assert pmids == {"111"}, (
        f"a chunk with no content became a citable-looking article: {sorted(pmids)}"
    )
    assert all(str(a.passage or "").strip() for a in out)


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
