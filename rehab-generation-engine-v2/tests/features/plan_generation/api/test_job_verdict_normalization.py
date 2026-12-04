"""The job status/inbox verdict must never downgrade a fail-closed abstention.

Root defect (found live): an emergency abstention stored as
``verdict="contraindicated"`` surfaced in the job status response — and the
Patient-360 inbox verdict badge — as ``"caution"``, because the response DTO
narrowed verdict to ``proceed|caution`` and the route collapsed everything else
to ``caution``. That silently downgrades an emergency stop to a mild caution.

The route now passes every current verdict through unchanged and only maps
genuinely-unknown legacy strings to ``caution`` (so an old row never 500s).
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.api.routes import _normalize_job_verdict


@pytest.mark.parametrize(
    "verdict",
    ["proceed", "caution", "contraindicated", "insufficient_information", "evidence_unavailable"],
)
def test_valid_verdicts_pass_through_unchanged(verdict):
    """Every current verdict — including the three fail-closed abstentions —
    reaches the doctor verbatim; none is downgraded."""
    assert _normalize_job_verdict(verdict) == verdict


def test_contraindicated_is_not_downgraded_to_caution():
    """Regression for the exact live bug: an emergency contraindicated
    abstention must NOT come back as 'caution'."""
    assert _normalize_job_verdict("contraindicated") == "contraindicated"


def test_none_stays_none():
    assert _normalize_job_verdict(None) is None


@pytest.mark.parametrize("legacy", ["escalate", "monitoring_only", "", "gibberish"])
def test_unknown_legacy_strings_fall_back_to_caution(legacy):
    """Truly-unknown / pre-vocabulary strings degrade to a valid verdict so the
    response model never 500s when a doctor opens an old inbox job."""
    assert _normalize_job_verdict(legacy) == "caution"
