"""An approval always names the exact revision the Doctor reviewed."""

import asyncio
from dataclasses import replace

import pytest
from pydantic import ValidationError
from app.features.plan_generation.api.schemas import ApproveRequestDTO, ApproveActivateRequestDTO
from app.features.plan_generation.application.approval_use_case import ApprovePlanUseCase
from app.features.plan_generation.domain import JobNotApprovable
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import (
    _CurrentRepo,
    _Writer,
    _decision,
    _plan,
)


@pytest.mark.parametrize(
    "payload", [{}, {"expected_edit_count": None}, {"expected_edit_count": -1}]
)
def test_approval_dto_requires_explicit_nonnegative_revision(payload):
    with pytest.raises(ValidationError):
        ApproveRequestDTO.model_validate(payload)


def test_zero_revision_and_atomic_activation_contract_remain_valid():
    assert ApproveRequestDTO.model_validate({"expected_edit_count": 0}).expected_edit_count == 0
    assert (
        ApproveActivateRequestDTO.model_validate(
            {"expected_patient_id": 1, "expected_edit_count": 0}
        ).expected_edit_count
        == 0
    )


@pytest.mark.parametrize("race", ["before_read", "between_read_and_claim"])
def test_omitted_revision_never_reaches_claim_or_writer_even_for_legacy_results(race):
    value = _plan(video_url="https://fixture.invalid/video.mp4")
    value.pop("__meta")
    value.pop("safety_alerts")
    repo = _CurrentRepo(value, edit_count=3 if race == "before_read" else 2)
    writer = _Writer()
    original_get = repo.get

    async def get(**kwargs):
        snapshot = await original_get(**kwargs)
        if race == "between_read_and_claim":
            # The actual SQL race is reproduced by the deployed probe; this
            # barrier pins rejection before any claim regardless of its timing.
            repo.rec = replace(repo.rec, edit_count=3)
        return snapshot

    repo.get = get
    with pytest.raises(JobNotApprovable, match="reviewed revision"):
        asyncio.run(ApprovePlanUseCase(repo, writer).execute(_decision(repo, )))
    assert not repo.claimed and writer.written is None
