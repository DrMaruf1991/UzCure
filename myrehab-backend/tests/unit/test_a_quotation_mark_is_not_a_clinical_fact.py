"""Typography does not decide whether a fact came from the case.

Staging job 61fdb3ae (Uzbek Cyrillic, 758-word case, build c96fa36,
2026-09-07): `CANDIDATE_TECHNICAL_FAILURE:missing_required_fields` after 57
seconds and no plan. Layer 1's source-quote check normalised WHITESPACE ONLY,
so a curly apostrophe against a straight one failed the comparison and, after
the one recovery call, failed the whole generation as a technical fault. The
runtime audit of the same day found that recovery call firing on 8 of 30
assessed runs, and both Uzbek scripts are where it lands hardest: `oʻ` and `gʻ`
are written with three different apostrophe characters in practice.

The check exists to answer one question — did this fact come from the text the
doctor supplied. These tests hold that it still answers exactly that: the words,
the numbers, the negations and their order must match, and a source the server
never supplied still fails. What no longer decides a generation is which
apostrophe someone typed.
"""

from __future__ import annotations

from app.features.plan_generation.application.llm_functions import (
    validate_assessed_fact_source_quotes as validate,
)

UZ = {"src-1": "Bemor oʻng tizza artroplastikasidan keyin — 4/10 ogʻriq bilan yuradi."}
RU = {"src-2": "Пациент ходит с одноопорной тростью; АД 148/86 мм рт. ст."}
EN = {"src-3": "The patient walks 50 m indoors with a single-point stick and close supervision."}


def _codes(quote: str, sources: dict[str, str], source_id: str) -> list[str]:
    return [i["code"] for i in validate([{"source_id": source_id, "source_quote": quote}], sources)]


def test_a_straight_apostrophe_matches_the_modifier_letter_the_case_used():
    assert _codes("Bemor o'ng tizza artroplastikasidan keyin", UZ, "src-1") == []


def test_a_hyphen_matches_the_em_dash_the_case_used():
    assert _codes("keyin - 4/10 ogʻriq", UZ, "src-1") == []


def test_case_still_decides_membership():
    """Case is NOT folded, and this is why: folding it let "Current seizure."
    match inside "No current seizure." — a quotation that inverts a negation by
    dropping the first word and capitalising the next."""
    assert _codes("Current seizure.", {"s": "No current seizure."}, "s") == ["SOURCE_QUOTE_MISMATCH"]
    assert _codes("no current seizure.", {"s": "No current seizure."}, "s") == ["SOURCE_QUOTE_MISMATCH"]


def test_a_non_breaking_space_matches_an_ordinary_one():
    assert _codes("АД 148/86", RU, "src-2") == []


def test_a_quote_that_is_not_in_the_case_still_fails():
    assert _codes("yurak xurujidan keyin", UZ, "src-1") == ["SOURCE_QUOTE_MISMATCH"]
    assert _codes("walks 500 m indoors", EN, "src-3") == ["SOURCE_QUOTE_MISMATCH"]


def test_a_negation_still_has_to_match():
    assert _codes("walks 50 m indoors without a single-point stick", EN, "src-3") == [
        "SOURCE_QUOTE_MISMATCH"
    ]


def test_a_suffix_of_another_word_is_still_not_a_quote():
    assert _codes("stable", {"src-4": "The patient is unstable on stairs."}, "src-4") == [
        "SOURCE_QUOTE_MISMATCH"
    ]


def test_a_source_the_server_never_supplied_still_fails():
    assert _codes("anything", EN, "src-nope") == ["SOURCE_QUOTE_UNKNOWN_SOURCE"]


def test_an_empty_quote_still_fails():
    assert _codes("   ", EN, "src-3") == ["SOURCE_QUOTE_MISSING"]
