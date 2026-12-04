"""A second doctor's Generate joins the running generation and may read it, and
nothing else (program C6, owner decision RC-6, ledger RC-6/D-5/TD14).

It answered 409 because every job route is scoped to the creating doctor. The
join now records a per-job read grant; the clinic and patient-assignment checks
stay the caller's own, and cancel/retry/approve stay the creating doctor's.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.features.plan_generation.api import routes
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.infrastructure.test_patient_single_flight import (  # noqa: F401
    _submit,
    db,
)


class _Doctor:
    def __init__(self, doctor_id):
        self.id = doctor_id
        self.role = "doctor"


async def test_a_colleague_joins_reads_and_cannot_cancel(db, monkeypatch):
    checked: list[tuple[int, int]] = []
    monkeypatch.setattr(
        routes,
        "assert_patient_access",
        lambda session, user, patient_id, clinic_id: checked.append((user.id, patient_id)),
    )
    first = await _submit(db, doctor_id=7)
    joined = await _submit(db, doctor_id=8, case="A second doctor, the same patient.")
    assert joined.joined and joined.job_id == first.job_id, "the colleague was refused"

    # Read: admitted, under the colleague's own patient-assignment check.
    routes.require_job_read_access(first.job_id, db, _Doctor(8), 1)
    assert checked == [(8, 1)]
    assert routes.job_owner_for_reader(db, job_id=first.job_id, doctor_id=8, clinic_id=1) == 7

    # Every other job route keeps the creating doctor's scope.
    with pytest.raises(HTTPException) as refused:
        routes.require_job_access(first.job_id, db, _Doctor(8), 1)
    assert refused.value.status_code == 404

    # A doctor who never joined, and another clinic, read nothing.
    assert routes.job_owner_for_reader(db, job_id=first.job_id, doctor_id=9, clinic_id=1) is None
    assert routes.job_owner_for_reader(db, job_id=first.job_id, doctor_id=8, clinic_id=2) is None
    with pytest.raises(HTTPException):
        routes.require_job_read_access(first.job_id, db, _Doctor(9), 1)
    assert db.get(PlanGenerationJob, first.job_id).doctor_id == 7
