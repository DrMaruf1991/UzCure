"""The lexical relevance filter must not discard the evidence it retrieved.

REPRODUCED FIRST, by executing the filter at HEAD before changing it
(2026-09-03). Two directions, both wrong:

REJECT — the filter compared only tokens of five characters or more, so the
most-studied conditions in rehabilitation produced an EMPTY comparable set and
the filter then rejected every article fetched for them:

    query            comparable tokens   on-target title kept?
    low back pain    []                  False
    knee pain        []                  False
    neck pain        []                  False
    hip pain         []                  False
    foot drop        []                  False
    gait speed       ['speed']           False
    falls risk       ['falls']           False

A full, on-target PubMed pack was retrieved and silently thrown away, and the
retriever returned nothing — indistinguishable downstream from "no literature
exists".

ACCEPT — one severity or chronicity word was enough to admit a different
disease:

    chronic low back pain      -> "Chronic kidney disease: exercise capacity..."   True
    chronic low back pain      -> "Chronic obstructive pulmonary disease..."       True
    severe knee osteoarthritis -> "Severe traumatic brain injury outcomes"         True

Three roots: the five-character floor removed clinical identity; severity words
were decisive; and "no comparable term" was encoded as "reject everything"
rather than as undecidable.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.features.plan_generation.infrastructure.evidence_retriever import (
    _RELEVANCE_MIN_TOKEN,
    _relevance_tokens,
    evidence_title_matches_query,
)


def _article(title: str):
    return SimpleNamespace(title=title, pmid="1", passage="p")


ON_TARGET = [
    ("low back pain", "Exercise therapy for low back pain: a systematic review"),
    ("knee pain", "Quadriceps strengthening for knee pain"),
    ("neck pain", "Neck pain: manual therapy and exercise"),
    ("hip pain", "Hip pain in older adults: a randomised trial"),
    ("foot drop", "Foot drop after stroke: ankle-foot orthosis"),
    ("gait speed", "Gait speed improvement after stroke rehabilitation"),
    ("falls risk", "Falls risk reduction in the elderly: balance training"),
    ("chronic low back pain", "Chronic low back pain: exercise dosage"),
    ("osteoarthritis knee", "Knee osteoarthritis exercise dosage: a randomised trial"),
    ("celecoxib enoxaparin bleeding", "Celecoxib and bleeding risk: a meta-analysis"),
    ("apixaban bleeding", "Apixaban in atrial fibrillation: bleeding outcomes"),
]

CROSS_DISEASE = [
    ("chronic low back pain", "Chronic kidney disease: exercise capacity in dialysis patients"),
    ("chronic low back pain", "Chronic obstructive pulmonary disease and pulmonary rehabilitation"),
    ("severe knee osteoarthritis", "Severe traumatic brain injury outcomes"),
    ("low back pain", "Diabetic retinopathy screening intervals"),
    ("knee pain", "Atrial fibrillation anticoagulation"),
    ("acute stroke", "Acute kidney injury after cardiac surgery"),
]


@pytest.mark.parametrize("query,title", ON_TARGET)
def test_on_target_evidence_is_kept(query, title):
    assert evidence_title_matches_query(_article(title), query) is True, (
        f"{query!r} discarded its own evidence: {title!r}"
    )


@pytest.mark.parametrize("query,title", CROSS_DISEASE)
def test_a_severity_word_alone_never_admits_another_disease(query, title):
    assert evidence_title_matches_query(_article(title), query) is False, (
        f"{query!r} admitted {title!r} on a qualifier alone"
    )


@pytest.mark.parametrize(
    "query", ["low back pain", "knee pain", "neck pain", "hip pain", "foot drop", "gait speed"]
)
def test_short_clinical_queries_have_comparable_terms(query):
    """The floor must not erase the identity of a condition."""
    terms = _relevance_tokens(query, drop_noise=True)
    assert terms, f"{query!r} has no comparable term, so the filter cannot judge it"


def test_the_floor_admits_the_short_words_rehabilitation_uses():
    assert _RELEVANCE_MIN_TOKEN <= 3
    for word in ("hip", "arm", "leg", "gait", "knee", "pain", "drop", "back", "neck", "foot"):
        assert _relevance_tokens(word, drop_noise=True) == {word}, word


def test_connectives_are_never_comparable_terms():
    assert _relevance_tokens("pain in the knee and the hip after surgery", drop_noise=True) == {
        "pain",
        "knee",
        "hip",
        "surgery",
    }


def test_undecidable_admits_rather_than_rejecting_everything():
    """A query with nothing comparable cannot claim an article is off-target."""
    assert _relevance_tokens("the and for", drop_noise=True) == set()
    assert evidence_title_matches_query(_article("Anything at all"), "the and for") is True


def test_an_empty_title_is_admitted_whatever_the_query():
    assert evidence_title_matches_query(_article(""), "low back pain") is True
    assert evidence_title_matches_query(_article(""), "osteoarthritis") is True


def test_morphological_variants_still_match():
    """The prefix rule exists for heparin/heparins, bleed/bleeding, NSAID/NSAIDs."""
    for query, title in (
        ("heparin bleeding", "Heparins in orthopaedic thromboprophylaxis"),
        ("nsaid gastric", "NSAIDs and gastric ulceration"),
        ("bleed risk", "Bleeding risk in anticoagulated patients"),
    ):
        assert evidence_title_matches_query(_article(title), query) is True, (query, title)
