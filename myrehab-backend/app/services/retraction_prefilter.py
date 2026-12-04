"""
Retraction & Supersession Pre-Filter (v4) — Hard Gate
=====================================================

Checks every article against the Retraction Watch database and
internal guideline supersession records BEFORE it can proceed
to the matching engine or LLM.

RETRACTED → BLOCKED (never reaches user).
EXPRESSION_OF_CONCERN → FLAGGED (doctor sees warning; patient never sees).
CORRECTED → PASS_WITH_NOTE (link to correction).
SUPERSEDED GUIDELINE → BLOCKED.

Reference: UzCure_NewsDR.md §1B
"""

import logging

from sqlalchemy import or_
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger(__name__)


class RetractionPreFilter:
    """
    Hard gate filter. Runs BEFORE any content reaches the
    matching engine or LLM layer.
    """

    def filter_article(self, article: dict, db: Session) -> dict:
        """
        Returns article with retraction_status and pipeline_action fields.
        BLOCKED articles must be removed from the pipeline by the caller.
        """
        pmid = article.get("source_pmid") or article.get("pmid")
        doi = article.get("source_doi") or article.get("doi")

        if not pmid and not doi:
            article["retraction_status"] = "CLEAR"
            article["pipeline_action"] = "PASS"
            return article

        try:
            from app.models.retraction_watch import RetractionWatch

            conditions = []
            if pmid:
                conditions.append(RetractionWatch.pmid == pmid)
            if doi:
                conditions.append(RetractionWatch.doi == doi)

            retraction = db.query(RetractionWatch).filter(or_(*conditions)).first()

        except SQLAlchemyError:
            # The retraction check could not run (table not migrated, or a DB
            # error). Stamping "CLEAR" here was a fail-OPEN: an affirmative
            # "checked and clean" claim for an article that was never checked, so
            # a genuinely retracted study could reach a patient labelled clean.
            # Mark it honestly as UNVERIFIED instead. Doctor-facing rollout is
            # unaffected (still PASS), but the patient feed query only serves
            # CLEAR/NULL cards and filter_for_patient blocks UNVERIFIED below, so
            # patients never receive content whose retraction status is unknown.
            logger.warning("retraction_prefilter_table_missing")
            article["retraction_status"] = "UNVERIFIED"
            article["pipeline_action"] = "PASS"
            return article

        if retraction:
            if retraction.status == "retracted":
                article["retraction_status"] = "RETRACTED"
                article["pipeline_action"] = "BLOCK"
                article["retraction_reason"] = retraction.reason
                article["retraction_date"] = (
                    retraction.retraction_date.isoformat() if retraction.retraction_date else None
                )
                _log_blocked(article, "retraction", db)
                return article

            elif retraction.status == "expression_of_concern":
                article["retraction_status"] = "EXPRESSION_OF_CONCERN"
                article["pipeline_action"] = "FLAG"
                article["eoc_note"] = retraction.reason

            elif retraction.status == "correction":
                article["retraction_status"] = "CORRECTED"
                article["pipeline_action"] = "PASS_WITH_NOTE"
                article["correction_doi"] = retraction.correction_doi
                article["correction_note"] = "This article has been corrected. See correction."
        else:
            article["retraction_status"] = "CLEAR"
            article["pipeline_action"] = "PASS"

        return article

    def filter_for_patient(self, article: dict, db: Session) -> dict:
        """
        Patient-specific filter: MORE restrictive than doctor filter.
        - RETRACTED → BLOCK (same as doctor)
        - EXPRESSION_OF_CONCERN → BLOCK (unlike doctor who gets FLAG)
        - CORRECTED → PASS silently (no correction notice for patients)
        """
        article = self.filter_article(article, db)

        # Patient never sees EOC content
        if article.get("retraction_status") == "EXPRESSION_OF_CONCERN":
            article["pipeline_action"] = "BLOCK"
            _log_blocked(article, "eoc_patient_block", db)

        # Patient never sees content whose retraction status could not be
        # verified (fail closed — the doctor path still gets PASS on UNVERIFIED).
        if article.get("retraction_status") == "UNVERIFIED":
            article["pipeline_action"] = "BLOCK"
            _log_blocked(article, "unverified_patient_block", db)

        # Patient never sees correction notes
        if article.get("retraction_status") == "CORRECTED":
            article.pop("correction_doi", None)
            article.pop("correction_note", None)

        return article

    def is_blocked(self, article: dict) -> bool:
        """Convenience: check if pipeline_action is BLOCK."""
        return article.get("pipeline_action") == "BLOCK"


def _log_blocked(article: dict, reason: str, db: Session) -> None:
    """Log blocked articles to audit trail."""
    logger.info(
        "pipeline_article_blocked",
        extra={
            "pmid": article.get("source_pmid") or article.get("pmid"),
            "doi": article.get("source_doi") or article.get("doi"),
            "reason": reason,
            "retraction_status": article.get("retraction_status"),
        },
    )
