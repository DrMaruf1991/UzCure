"""Canonical lifecycle enum + RehabPlan validator coverage."""
from __future__ import annotations

import pytest

from app.domain.plan.lifecycle import (
    ACTIVE_STATUSES,
    PENDING_STATUSES,
    TERMINAL_STATUSES,
    PlanStatus,
    RiskLevel,
    SafetyVerdict,
    TRANSITIONS,
)
from app.models.rehab_plan import RehabPlan


# ── enum coerce / reject ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("draft_auto", PlanStatus.DRAFT),
        ("pending", PlanStatus.DRAFT),
        ("awaiting_approval", PlanStatus.VALIDATED),
        ("pending_approval", PlanStatus.VALIDATED),
        ("awaiting_start", PlanStatus.DELIVERED),
        ("delayed", PlanStatus.ACTIVE),
        ("draft", PlanStatus.DRAFT),
        ("approved", PlanStatus.APPROVED),
    ],
)
def test_plan_status_coerce(raw, expected):
    assert PlanStatus(raw) is expected


def test_plan_status_rejects_unknown():
    with pytest.raises(ValueError):
        PlanStatus("bogus")


def test_safety_verdict_legacy_block_coerce():
    assert SafetyVerdict("BLOCK") is SafetyVerdict.HARD_RESTRICT


def test_safety_verdict_rejects_unknown():
    with pytest.raises(ValueError):
        SafetyVerdict("UNKNOWN")


# ── derived sets ──────────────────────────────────────────────────────


def test_pending_set_contains_draft_and_validated():
    assert PlanStatus.DRAFT in PENDING_STATUSES
    assert PlanStatus.VALIDATED in PENDING_STATUSES
    assert PlanStatus.APPROVED not in PENDING_STATUSES


def test_active_set_excludes_pending_and_terminal():
    assert PlanStatus.ACTIVE in ACTIVE_STATUSES
    assert PlanStatus.DRAFT not in ACTIVE_STATUSES
    assert PlanStatus.COMPLETED not in ACTIVE_STATUSES


def test_terminal_set_includes_completed_expired_rejected_blocked():
    assert PlanStatus.COMPLETED in TERMINAL_STATUSES
    assert PlanStatus.EXPIRED in TERMINAL_STATUSES
    assert PlanStatus.REJECTED in TERMINAL_STATUSES
    assert PlanStatus.BLOCKED in TERMINAL_STATUSES


# ── transition map sanity ─────────────────────────────────────────────


def test_transition_terminal_states_empty():
    assert TRANSITIONS[PlanStatus.BLOCKED] == frozenset()
    assert TRANSITIONS[PlanStatus.EXPIRED] == frozenset()


def test_transition_canonical_paths():
    assert PlanStatus.VALIDATED in TRANSITIONS[PlanStatus.DRAFT]
    assert PlanStatus.APPROVED in TRANSITIONS[PlanStatus.VALIDATED]
    assert PlanStatus.DELIVERED in TRANSITIONS[PlanStatus.APPROVED]
    assert PlanStatus.ACTIVE in TRANSITIONS[PlanStatus.DELIVERED]
    assert PlanStatus.COMPLETED in TRANSITIONS[PlanStatus.ACTIVE]


def test_transition_map_uses_only_canonical_keys():
    # Sinonim keys must not appear after Sprint 3 cleanup.
    forbidden = {"draft_auto", "awaiting_approval", "pending_approval",
                 "awaiting_start", "delayed", "pending", "pending_review"}
    canonical_keys = {k.value for k in TRANSITIONS}
    assert canonical_keys.isdisjoint(forbidden)


# ── ORM @validates ────────────────────────────────────────────────────


def test_model_validator_coerces_legacy_status():
    p = RehabPlan()
    p.status = "draft_auto"
    assert p.status == PlanStatus.DRAFT.value
    p.status = "awaiting_start"
    assert p.status == PlanStatus.DELIVERED.value


def test_model_validator_rejects_invalid_status():
    p = RehabPlan()
    with pytest.raises(ValueError):
        p.status = "bogus"


def test_model_validator_syncs_is_approved():
    p = RehabPlan()
    p.status = "approved"
    assert p.is_approved is True
    p.status = "rejected"
    assert p.is_approved is False


def test_model_validator_syncs_is_paused():
    p = RehabPlan()
    p.status = "paused"
    assert p.is_paused is True
    p.status = "active"
    assert p.is_paused is False


def test_model_validator_coerces_legacy_safety_verdict():
    p = RehabPlan()
    p.safety_verdict = "BLOCK"
    assert p.safety_verdict == SafetyVerdict.HARD_RESTRICT.value


def test_model_validator_rejects_invalid_safety_verdict():
    p = RehabPlan()
    with pytest.raises(ValueError):
        p.safety_verdict = "INVALID"


def test_model_validator_accepts_canonical_risk_level():
    p = RehabPlan()
    p.risk_level = RiskLevel.HIGH_RISK.value
    assert p.risk_level == RiskLevel.HIGH_RISK.value


def test_model_validator_rejects_invalid_risk_level():
    p = RehabPlan()
    with pytest.raises(ValueError):
        p.risk_level = "unknown_risk"
