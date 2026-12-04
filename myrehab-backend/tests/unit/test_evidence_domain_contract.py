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


def test_unrecognized_domain_is_loud_not_silent(caplog):
    q = EvidenceQuery(condition="x", domain="free text sentence")
    with caplog.at_level("WARNING"), pytest.raises(ValueError, match="explicit intervention"):
        _intervention_for(q)
    assert any("evidence_domain_unrecognized" in r.message for r in caplog.records)


def test_drug_interaction_domain_maps_to_drug_framing():
    q = EvidenceQuery(condition="NSAID LMWH bleeding", domain="drug_interaction")
    assert "drug interaction" in _intervention_for(q)
