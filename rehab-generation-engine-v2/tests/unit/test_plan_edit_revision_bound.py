"""A plan edit is bound to the revision the doctor edited.

Two reviewers on the same plan: the second edit must not merge silently over
the first. The use case refuses (409 through JobNotApprovable) when the job's
edit_count is not the one the client expected, both from the snapshot it read
and from the repository's compare-and-set (-2). An edit without an expected
revision keeps applying to whatever is current (older clients).
"""
import asyncio

import pytest

from app.features.plan_generation.application.approval_use_case import (
    EditPlanUseCase,
    JobNotApprovable,
)
from app.features.plan_generation.domain.approval import (
    ApprovalDecision,
    ApprovalDecisionKind,
)
from tests.features.plan_generation.api.current_plan_fixture import edit_fields
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations



def _plan():
    """A schema-valid plan synthesised from the real contract (see
    test_candidate_delivery_path_edit.py)."""
    from tests.bench.candidate_hooks import delivered_plan

    return delivered_plan(["EX-1"])


class _Job:
    def __init__(self, edit_count):
        self.status = "succeeded"
        # As production stores it: the English master and its four presentations.
        self.result = current_presentations({"__meta": {"safety": {"pipeline": "three-layer"}}, **_plan()})
        self.edit_count = edit_count


class _Jobs:
    def __init__(self, edit_count, cas_result=None):
        self._job = _Job(edit_count)
        self._cas = cas_result
        self.calls = []

    async def get(self, **_):
        return self._job

    async def update_result(
        self, *, job_id, doctor_id, clinic_id, result, expected_edit_count=None, counts_as_edit=True
    ):
        self.calls.append(expected_edit_count)
        if self._cas is not None:
            return self._cas
        return (self._job.edit_count or 0) + 1


def _run(jobs, expected):
    return asyncio.run(
        EditPlanUseCase(jobs).execute(
            ApprovalDecision(
                job_id="job-1",
                doctor_id=9,
                clinic_id=1,
                kind=ApprovalDecisionKind.EDIT,
                edited_result=_plan(),
                expected_edit_count=expected,
                # What the shipped web client sends with every edit.
                **edit_fields(jobs._job.result),
            )
        )
    )


def test_matching_revision_is_written_and_incremented():
    jobs = _Jobs(edit_count=3)
    outcome = _run(jobs, expected=3)
    assert outcome.edit_count == 4
    assert jobs.calls == [3]


def test_stale_revision_is_refused_before_any_write():
    jobs = _Jobs(edit_count=4)
    with pytest.raises(JobNotApprovable) as refused:
        _run(jobs, expected=3)
    assert refused.value.reason == "STALE_REVISION"
    assert "revision 4" in str(refused.value)
    assert jobs.calls == []


def test_an_edit_naming_no_language_is_refused_before_any_write_whatever_its_revision():
    """The request's own shape is checked first: an edit that does not name the
    view it was made in cannot be read at all, so it is refused for that, stale
    or not, and nothing is written either way."""
    for expected in (3, 4):
        jobs = _Jobs(edit_count=4)
        with pytest.raises(JobNotApprovable) as refused:
            asyncio.run(EditPlanUseCase(jobs).execute(ApprovalDecision(
                job_id="job-1", doctor_id=9, clinic_id=1, kind=ApprovalDecisionKind.EDIT,
                edited_result=_plan(), expected_edit_count=expected,
            )))
        assert refused.value.reason == "MASTER_EDIT_REQUIRED"
        assert jobs.calls == []


def test_repository_compare_and_set_refusal_is_a_conflict_not_a_write():
    jobs = _Jobs(edit_count=3, cas_result=-2)
    with pytest.raises(JobNotApprovable):
        _run(jobs, expected=3)


def test_edit_without_expected_revision_applies_to_current():
    jobs = _Jobs(edit_count=7)
    outcome = _run(jobs, expected=None)
    assert outcome.edit_count == 8
    assert jobs.calls == [None]
