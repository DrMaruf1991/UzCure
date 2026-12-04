"""MyHub must not show the same item twice.

Measured on production: cme_events holds three rows and two of them are the same
congress — "ESC Congress 2026", ids 1 and 2, identical name and start_date — so
the Congress & CME tab listed it twice. doctor_journal_feeds holds 70 rows for
doctor 1 with two titles appearing twice (ids 33/56, 36/59), so the News tab
listed those twice.

They are separate rows with separate primary keys, and the UI keys its list on
`id`, so nothing in the rendering could tell them apart.

A uniqueness constraint would not have caught the journal pair either, but not
for the reason first assumed: those rows carry real, distinct PMIDs (40014670
and 40013746). They are the same guideline co-published in two journals and
indexed twice — two genuine records that render as two identical-looking cards,
because the card shows the title and never the journal.

These tests pin the identity rule itself — what counts as "the same item" — and
the properties that make it safe: an annual congress that legitimately recurs is
not collapsed into its previous year, rows with no identity at all are passed
through rather than folded into one, and the cost of keying on what is displayed
is stated rather than hidden.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from app.services.content_identity import dedupe_by, event_identity, journal_identity


def _event(id, name, start):
    return SimpleNamespace(id=id, name=name, start_date=start)


def _journal(id, title, pmid=None, doi=None):
    return SimpleNamespace(id=id, title=title, source_pmid=pmid, source_doi=doi)


def test_the_production_congress_duplicate_collapses():
    rows = [
        _event(1, "ESC Congress 2026", date(2026, 8, 28)),
        _event(2, "ESC Congress 2026", date(2026, 8, 28)),
        _event(3, "Uzbek Rehabilitation Forum", date(2026, 9, 10)),
    ]
    kept = dedupe_by(rows, event_identity)
    assert [r.id for r in kept] == [1, 3], (
        "Expected the duplicate congress to collapse and the distinct one to survive."
    )


def test_an_annual_congress_is_not_collapsed_into_last_year():
    """The reason identity is (name, start_date) and not name alone."""
    rows = [
        _event(1, "ESC Congress", date(2026, 8, 28)),
        _event(2, "ESC Congress", date(2027, 8, 27)),
    ]
    assert [r.id for r in dedupe_by(rows, event_identity)] == [1, 2], (
        "A recurring congress must keep each year; collapsing them would hide a real event."
    )


def test_case_and_whitespace_do_not_defeat_the_rule():
    rows = [
        _event(1, "ESC Congress 2026", date(2026, 8, 28)),
        _event(2, "  esc congress 2026 ", date(2026, 8, 28)),
    ]
    assert [r.id for r in dedupe_by(rows, event_identity)] == [1]


def test_the_production_journal_duplicate_collapses():
    """The exact rows a doctor sees twice, with the PMIDs they really carry.

    36 and 59 are the same guideline co-published in two journals, so both are
    genuine PubMed records with different PMIDs. The card shows the title, the
    bottom line and the specialty and never the journal, so the reader is shown
    two entries they cannot tell apart. This is a display rule, and it collapses
    on what is displayed.
    """
    title = "2025 ACC/AHA/ACEP/NAEMSP/SCAI Guideline for the Management of Acute Coronary Syndromes"
    rows = [
        _journal(36, title, pmid="40014670"),
        _journal(59, title, pmid="40013746"),
        _journal(60, "Another paper", pmid="1"),
    ]
    assert [r.id for r in dedupe_by(rows, journal_identity)] == [36, 60]


def test_differing_titles_are_both_kept_even_under_one_pmid():
    """The cost of keying on what is shown, stated explicitly.

    Two records of one article under different titles stay as two entries. That
    is the deliberate trade: the reader can tell those apart, and cannot tell
    two identical titles apart.
    """
    rows = [
        _journal(1, "Guideline for ACS", pmid="40123456"),
        _journal(2, "2025 Guideline for ACS (corrected title)", pmid="40123456"),
    ]
    assert [r.id for r in dedupe_by(rows, journal_identity)] == [1, 2]


def test_identifier_still_separates_untitled_rows():
    rows = [_journal(1, "", pmid="1"), _journal(2, "", pmid="2")]
    assert [r.id for r in dedupe_by(rows, journal_identity)] == [1, 2]


def test_rows_with_no_identity_are_kept_not_merged():
    """Otherwise every incomplete row would collapse into a single entry."""
    rows = [_journal(1, "", pmid=""), _journal(2, "", pmid=""), _event(3, "", None)]
    assert len(dedupe_by(rows[:2], journal_identity)) == 2
    assert len(dedupe_by([rows[2]], event_identity)) == 1


def test_order_is_preserved_and_the_first_row_survives():
    """Callers sort first, so "first" is the row the reader should see."""
    rows = [_journal(10, "A"), _journal(11, "B"), _journal(12, "A"), _journal(13, "C")]
    assert [r.id for r in dedupe_by(rows, journal_identity)] == [10, 11, 13]
