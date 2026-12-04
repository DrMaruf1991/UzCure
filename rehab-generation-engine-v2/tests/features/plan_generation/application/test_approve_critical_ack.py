"""Unit tests for the Warn-Never-Block CRITICAL acknowledgment gate on the
new approval path (ApprovePlanUseCase). Closes second-audit finding 2:
mobile/web approval-time safety parity.

These use in-memory fakes (no DB), so they run in the normal SQLite test job
and actually gate against regression — unlike the real-DB integration suite,
which is Postgres-only and excluded from CI.
"""
import pytest

from app.features.plan_generation.application.approval_use_case import (
    ApprovePlanUseCase,
    _result_has_block_ddi,
)
from app.features.plan_generation.application.ports import JobRecord
from app.features.plan_generation.domain import (
    ApprovalDecision,
    ApprovalDecisionKind,
    CriticalAckRequired,
)


def _plan(*, with_block_ddi: bool) -> dict:
    # Explicit synthetic cadence makes this a complete prescription, so these
    # tests reach the acknowledgment gate. This is test data, not a default.
    p = {"plan_metadata": {"patient_id": "1", "diagnosis_short": "Knee osteoarthritis", "start_date": "2026-09-21"}, "phases": [{"phase_name": "Early", "goal": "Reduce pain", "exercises": [{"name": "Seated knee extension", "sets": 3, "reps": 12, "days_per_week": 5}]}]}
    if with_block_ddi:
        p["drug_interactions"] = [
            {"title": "Warfarin + NSAID", "severity": "Block",
             "description": "Bleeding risk for this patient."}
        ]
    else:
        p["drug_interactions"] = [{"title": "A + B", "severity": "OK"}]
    return p


class _FakeJobRepo:
    """Minimal JobRepo: returns a succeeded job; records whether it was claimed."""

    def __init__(self, result: dict):
        from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
        result = current_presentations(result)
        self._rec = JobRecord(
            job_id="job1", status="succeeded", progress_step="done",
            result=result, error_code=None, error_message=None,
            created_at="2026-01-01T00:00:00Z", started_at=None, completed_at=None,
        )
        self.claimed = False
        self.marked_approved = False

    async def get(self, *, job_id, doctor_id, clinic_id):
        return self._rec

    async def claim_for_approval(self, *, job_id, doctor_id, clinic_id, expected_edit_count=None):
        self.claimed = True
        return True

    async def release_approval_claim(self, *, job_id, doctor_id, clinic_id):
        pass

    async def mark_approved(self, *, job_id, doctor_id, clinic_id, plan_id):
        self.marked_approved = True


class _FakeWrite:
    plan_id = 42
    patient_id = 1
    phase_count = 2
    exercise_count = 2
    medication_count = 1
    daily_task_count = 0
    output_language = "uz"


class _FakePlanWriter:
    async def write_approved_plan(self, *, job_id, doctor_id, clinic_id, result_json, approved_by_id):
        return _FakeWrite()


def _decision(jobs, *, acknowledged: bool) -> ApprovalDecision:
    return ApprovalDecision(
        job_id="job1", doctor_id=1, clinic_id=1,
        kind=ApprovalDecisionKind.APPROVE,
        expected_edit_count=0,
        critical_safety_acknowledged=acknowledged,
        expected_master_revision=jobs._rec.result['__meta']['artifact']['clinical_master']['revision'],
    )


# ── the detection helper ──

def test_detect_block_ddi_true_and_false():
    assert _result_has_block_ddi(_plan(with_block_ddi=True)) is True
    assert _result_has_block_ddi(_plan(with_block_ddi=False)) is False
    assert _result_has_block_ddi(None) is False
    assert _result_has_block_ddi({}) is False
    assert _result_has_block_ddi({"drug_interactions": [{"severity": "BLOCK"}]}) is True
    assert _result_has_block_ddi(
        {"drug_exercise_interaction_matrix": [{"severity": "block"}]}
    ) is True


# ── the gate ──

@pytest.mark.asyncio
async def test_critical_block_ddi_without_ack_raises_and_does_not_claim():
    jobs = _FakeJobRepo(_plan(with_block_ddi=True))
    uc = ApprovePlanUseCase(jobs, _FakePlanWriter())
    with pytest.raises(CriticalAckRequired):
        await uc.execute(_decision(jobs, acknowledged=False))
    assert jobs.claimed is False
    assert jobs.marked_approved is False


@pytest.mark.asyncio
async def test_critical_block_ddi_with_ack_proceeds_to_approval():
    jobs = _FakeJobRepo(_plan(with_block_ddi=True))
    uc = ApprovePlanUseCase(jobs, _FakePlanWriter())
    outcome = await uc.execute(_decision(jobs, acknowledged=True))
    assert jobs.claimed is True
    assert jobs.marked_approved is True
    assert outcome.plan_id == 42


@pytest.mark.asyncio
async def test_non_critical_plan_approves_without_ack():
    """No Block-DDI -> no acknowledgment needed (gate is per-patient-critical only)."""
    jobs = _FakeJobRepo(_plan(with_block_ddi=False))
    uc = ApprovePlanUseCase(jobs, _FakePlanWriter())
    outcome = await uc.execute(_decision(jobs, acknowledged=False))
    assert jobs.marked_approved is True
    assert outcome.plan_id == 42
