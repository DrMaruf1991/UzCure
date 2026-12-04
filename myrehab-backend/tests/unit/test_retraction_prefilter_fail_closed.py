"""Retraction pre-filter must fail CLOSED when it cannot verify an article.

Regression for a silent fail-open: on a DB error / unmigrated table the filter
stamped articles "CLEAR"/"PASS" — an affirmative "checked and clean" claim for
an article that was never checked, so a genuinely retracted study could reach a
patient labelled clean. It must now mark such articles UNVERIFIED, and the
patient path must block them.
"""
from __future__ import annotations

from sqlalchemy.exc import SQLAlchemyError

from app.services.retraction_prefilter import RetractionPreFilter


class _BrokenDB:
    """A session whose retraction query always fails (table missing / poisoned)."""

    def query(self, *a, **k):
        raise SQLAlchemyError("relation \"retraction_watch\" does not exist")


def test_db_error_marks_unverified_not_clear():
    art = {"source_pmid": "12345678"}
    out = RetractionPreFilter().filter_article(dict(art), _BrokenDB())
    assert out["retraction_status"] == "UNVERIFIED"  # never a false "CLEAR"
    assert out["retraction_status"] != "CLEAR"


def test_patient_path_blocks_unverified():
    art = {"source_pmid": "12345678"}
    out = RetractionPreFilter().filter_for_patient(dict(art), _BrokenDB())
    # Patient must never receive content whose retraction status is unknown.
    assert out["retraction_status"] == "UNVERIFIED"
    assert out["pipeline_action"] == "BLOCK"
    assert RetractionPreFilter().is_blocked(out) is True


def test_no_identifier_still_passes_as_clear():
    # An article with no PMID/DOI has nothing to check (distinct from a failed
    # check) — that genuine "nothing to verify" case is unchanged.
    out = RetractionPreFilter().filter_article({}, _BrokenDB())
    assert out["retraction_status"] == "CLEAR"
    assert out["pipeline_action"] == "PASS"
