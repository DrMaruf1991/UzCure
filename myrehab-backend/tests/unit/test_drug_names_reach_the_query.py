"""A drug-evidence search must actually name the drugs.

`_retrieve_evidence_for_gap` scoped the drug domain by folding the medication
names into the condition string:

    drug_condition = f"{condition} ({', '.join(meds[:5])})"

and `normalise_condition` strips bracketed content, because lab values and
staging asides ("(eGFR 24)") corrupt the PubMed query grammar. Each function is
right on its own. Together they delete the payload. Executed:

    "Right total hip arthroplasty (amlodipine, metformin, alendronate)"
      -> 'total hip arthroplasty'

So the drug search became the exercise search with a different intervention
term, and the PubMed query taken from the deployed system's own logs was:

    (total knee replacement) AND (drug interaction) AND (rehabilitation OR ...)

No drug is named anywhere in it. Interactions require RETRIEVED_EVIDENCE support
by design, so nothing could ever ground one — measured: a post-THA case on
amlodipine, metformin and alendronate, complete prescription data, 12 articles
retrieved, `drug_interactions: []`.

Drug names now travel as their own field and the adapter composes them into the
query, instead of being smuggled through a string that is designed to be
stripped.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import (
    build_pubmed_term,
    normalise_condition,
)

CONDITION = "Right total hip arthroplasty"
DRUGS = ("amlodipine", "metformin", "alendronate")


def test_the_old_smuggling_route_is_still_stripped() -> None:
    """The behaviour that caused this, asserted so it cannot be argued away."""
    smuggled = f"{CONDITION} ({', '.join(DRUGS)})"
    assert normalise_condition(smuggled) == "total hip arthroplasty"
    for drug in DRUGS:
        assert drug not in normalise_condition(smuggled)


def test_every_drug_reaches_the_query() -> None:
    term = build_pubmed_term(EvidenceQuery(condition=CONDITION, domain="drug_interaction", drugs=DRUGS))
    for drug in DRUGS:
        assert drug in term, f"{drug} is missing from: {term}"


def test_the_drugs_are_an_or_group_not_a_conjunction() -> None:
    """A patient on three drugs has evidence about any of them, rarely all."""
    term = build_pubmed_term(EvidenceQuery(condition=CONDITION, domain="drug_interaction", drugs=DRUGS))
    assert "amlodipine OR metformin OR alendronate" in term


def test_the_condition_is_still_present() -> None:
    term = build_pubmed_term(EvidenceQuery(condition=CONDITION, domain="drug_interaction", drugs=DRUGS))
    assert "total hip arthroplasty" in term


def test_other_domains_are_unchanged_by_drugs() -> None:
    """Only the drug domain scopes by medication."""
    term = build_pubmed_term(EvidenceQuery(condition=CONDITION, domain="exercise", drugs=DRUGS))
    for drug in DRUGS:
        assert drug not in term


def test_no_drugs_still_builds_a_valid_drug_query() -> None:
    term = build_pubmed_term(EvidenceQuery(condition=CONDITION, domain="drug_interaction"))
    assert "total hip arthroplasty" in term
    assert "OR )" not in term and "()" not in term


@pytest.mark.parametrize("bad", [("",), ("   ",), ("amlodipine", ""), (None,)])
def test_empty_and_malformed_drug_names_are_dropped(bad) -> None:
    term = build_pubmed_term(EvidenceQuery(condition=CONDITION, domain="drug_interaction", drugs=bad))
    assert "()" not in term and "OR )" not in term and "( OR" not in term


def test_a_drug_name_cannot_break_the_query_grammar() -> None:
    """PubMed parentheses are structural; a name carrying them would corrupt it."""
    term = build_pubmed_term(
        EvidenceQuery(condition=CONDITION, domain="drug_interaction", drugs=("amlodipine (besylate)",))
    )
    assert term.count("(") == term.count(")"), term


def test_the_query_stays_deterministic() -> None:
    query = EvidenceQuery(condition=CONDITION, domain="drug_interaction", drugs=DRUGS)
    assert build_pubmed_term(query) == build_pubmed_term(query)
