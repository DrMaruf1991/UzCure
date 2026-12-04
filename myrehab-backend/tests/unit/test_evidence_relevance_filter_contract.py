"""Contract: the relevance filter rejects cross-population evidence, and nothing
else.

RC-25, proven on live job 59ad5022 (2026-08-30). `evidence_title_matches_query`
compared the model-authored query and the PubMed title by EXACT token equality
with a >=5 character cutoff, treating hyphens as word characters. Clinical
vocabulary does not survive that test:

    query "NSAID low-molecular-weight heparin bleed"
    title "Low molecular weight heparin thromboprophylaxis after knee replacement"

`low-molecular-weight` is one token; `low molecular weight` is three, so they can
never be equal. `NSAIDs` != `NSAID`, `heparins` != `heparin`, `bleeding` !=
`bleed`. Every retrieved article for the celecoxib + enoxaparin interaction need
was therefore discarded at every relaxation step, `evidence_by_query` for that
need came back empty, and the generation died reporting
`SAFETY_INTERPRETATION_BLOCKED:required_safety_evidence_unavailable` - claiming
no evidence existed for evidence PubMed had just returned.

Same architectural condition as RC-11, one filter later: retrieval admits an
article, a downstream lexical rule rejects it by a different standard, and the
gate blames the evidence.
"""

import pytest

from app.features.plan_generation.infrastructure.evidence_retriever import (
    evidence_title_matches_query,
)


class _Article:
    def __init__(self, title: str) -> None:
        self.title = title


ON_TARGET = [
    "Bleeding risk with non-steroidal anti-inflammatory drugs and low molecular weight heparins: a systematic review",
    "NSAIDs and anticoagulants: gastrointestinal bleeding risk",
    "Low molecular weight heparin thromboprophylaxis after knee replacement",
]

OFF_TARGET = [
    "Cognitive behavioural therapy for adolescent depression: a randomised trial",
    "Metformin versus insulin in gestational diabetes mellitus",
    "Photosynthesis efficiency in maize under drought stress",
]


@pytest.mark.parametrize(
    "query",
    [
        "NSAID low-molecular-weight heparin bleed",
        "NSAID low-molecular-weight heparin",
        "NSAID low-molecular-weight",
    ],
)
@pytest.mark.parametrize("title", ON_TARGET)
def test_on_target_evidence_survives_every_relaxation_step(query, title):
    """The exact live shape. The third query is the last relaxation step, where
    the old rule discarded even the article naming the drug class outright."""

    assert evidence_title_matches_query(_Article(title), query) is True


@pytest.mark.parametrize("query", ["NSAID low-molecular-weight heparin bleed", "total knee arthroplasty precautions"])
@pytest.mark.parametrize("title", OFF_TARGET)
def test_cross_population_evidence_is_still_rejected(query, title):
    """The filter's actual purpose is unchanged: unrelated clinical vocabularies
    share no prefix, so they are still dropped."""

    assert evidence_title_matches_query(_Article(title), query) is False


def test_hyphenation_is_not_a_semantic_difference():
    """A hyphen is a spelling choice, not a different concept."""

    for query in ("low-molecular-weight heparin", "low molecular weight heparin"):
        for title in ("Low molecular weight heparin trial", "Low-molecular-weight heparin trial"):
            assert evidence_title_matches_query(_Article(title), query) is True


def test_morphological_variants_match():
    assert evidence_title_matches_query(_Article("Heparins in surgery"), "heparin prophylaxis")
    assert evidence_title_matches_query(_Article("Bleeding after arthroplasty"), "arthroplasty bleed")
    assert evidence_title_matches_query(_Article("NSAIDs in older adults"), "NSAID safety")


def test_an_undecidable_query_admits_and_an_untitled_article_passes():
    """CHANGED 2026-09-03, and the change is the point.

    A query whose every token is generic noise gives this filter nothing to
    compare, and it used to encode that as "reject everything". Executed at
    HEAD before the change: "low back pain", "knee pain", "neck pain", "hip
    pain" and "foot drop" all produced an empty comparable set, so a full
    on-target PubMed pack was fetched and then silently discarded for the
    most-studied conditions in rehabilitation. Undecidable is not reject: the
    filter's only job is to catch an obviously cross-population article, and it
    cannot claim one when it cannot compare. Retrieval already targeted the
    query, and every consequential claim is still grounded in a real passage
    downstream.
    """

    assert evidence_title_matches_query(_Article("Anything at all"), "clinical patients therapy") is True
    # No usable title -> cannot judge -> do not discard retrieved evidence.
    assert evidence_title_matches_query(_Article(""), "total knee arthroplasty") is True


def test_a_short_query_token_cannot_match_everything():
    """Prefix matching must not degenerate. The floor is three characters now,
    so `hip`, `gait`, `knee` and `pain` are comparable - but an unrelated
    literature title still shares none of them."""

    assert evidence_title_matches_query(_Article("Maize drought stress"), "low pain hip") is False
