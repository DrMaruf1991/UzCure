"""Regression: the evidence-need domain contract (RC-11, 2026-08-30, job 4cd7f2db).

The interpreter authored free-text sentences into SafetyEvidenceNeed.domain;
the retriever silently defaulted unrecognized domains to "rehabilitation" and
rehab-intersected drug-safety searches, which structurally return zero, so the
required-evidence gate failed a fully coherent TKA case.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import (
    _intervention_for,
)


def test_an_unrecognized_domain_substitutes_no_search_term():
    """No domain, known or not, becomes "rehabilitation" or any other server word:
    the question is searched as written (HX keyword maps), so RC-11's rehab
    intersection of a drug-safety search cannot happen."""
    q = EvidenceQuery(condition="x", domain="free text sentence")
    assert _intervention_for(q) == ""


def test_a_drug_question_is_searched_by_its_own_drugs_not_a_domain_phrase():
    q = EvidenceQuery(condition="NSAID LMWH bleeding", domain="drug_interaction", drugs=("enoxaparin",))
    assert _intervention_for(q) == "((enoxaparin))"
    assert "drug interaction" not in _intervention_for(q)
