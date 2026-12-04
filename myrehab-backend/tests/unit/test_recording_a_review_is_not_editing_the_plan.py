"""The receipt can only mean something if an honest approval leaves it clean.

Live approval on staging (job 993cb5ea, build dd33d60, 2026-09-07): an unedited
draft, three safety findings acknowledged, nothing changed. The activation
receipt came back

    reviewed_edit_count  = 0
    activated_edit_count = 1

The receipt exists to answer one question — was the revision the doctor approved
the revision that reached the patient — and it answered "no" about an approval
in which nothing had happened.

The approval writes the doctor's own decisions (finding dispositions, media
acceptances) back into `result_json`, and `update_result` moved the revision on
every write, including that one. Since every plan carries safety alerts, every
honest approval produced the mismatch, and a genuine late edit produced exactly
the same one: a control whose signal never varies is not a control.
"""

from __future__ import annotations

import inspect
from pathlib import Path

from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo


def test_the_repository_can_write_without_moving_the_revision():
    signature = inspect.signature(SqlJobRepo.update_result)
    assert "counts_as_edit" in signature.parameters
    assert signature.parameters["counts_as_edit"].default is True, "an edit is still an edit"


def test_only_the_approval_writes_without_counting():
    """One caller, named. A second one appearing without a reason in front of
    it is how a revision guard quietly stops guarding."""
    callers = []
    for path in Path("app/features/plan_generation").rglob("*.py"):
        for line in path.read_text(encoding="utf-8").splitlines():
            # the keyword argument as it appears at a CALL, not in the prose
            # that defines or explains it
            if line.strip() == "counts_as_edit=False,":
                callers.append(path.as_posix())
                break
    assert callers == [
        "app/features/plan_generation/application/approval_use_case.py"
    ], callers


def test_the_edit_path_still_counts_and_still_takes_the_compare_and_set():
    source = Path(
        "app/features/plan_generation/application/approval_use_case.py"
    ).read_text(encoding="utf-8")
    edit_call = source[source.index("edit_count = await self._jobs.update_result(") :][:400]
    assert "expected_edit_count=decision.expected_edit_count" in edit_call
    assert "counts_as_edit" not in edit_call, "an edit must still move the revision"


def test_the_source_says_why_the_approval_write_does_not_count():
    source = Path(
        "app/features/plan_generation/application/approval_use_case.py"
    ).read_text(encoding="utf-8")
    block = source[: source.index("counts_as_edit=False")]
    tail = block[-500:]
    assert "record" in tail.lower() and "review" in tail.lower()
