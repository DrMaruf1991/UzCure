"""An activation receipt proves delivery of the REVIEWED revision, in a plan language (ASTRA-04).

Independent audit ASTRA-04 (2026-10-09): a receipt naming reviewed revision 3
and activated revision 2 or 999, or `output_language: "xx-invalid"`, was a
valid response: the schema declared `output_language: str` and nothing bound
the two counts. The engine defines their relationship: approval refuses a
stale revision and records the doctor's review with counts_as_edit=False
(approval_use_case, job_repo.update_result), so the activated revision IS the
reviewed one. A receipt that says otherwise is refused, and the approval it
would have reported is rolled back.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.features.plan_generation.application.activate_use_case import (
    ActivationReceipt,
    ApproveActivatePlanUseCase,
)
from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind, JobNotApprovable

_AT = datetime(2026, 10, 9, 8, 0, tzinfo=timezone.utc)
_GOOD = ActivationReceipt(
    job_id="job-1", plan_id=5, patient_id=1, version_number=1.1,
    reviewed_edit_count=3, activated_edit_count=3,
    approved_at=_AT, delivered_at=_AT, output_language="ru",
)


class _Tx:
    def __init__(self, *, replayed=None, read=None):
        self.replayed, self.read = replayed, read
        self.recorded, self.rolled_back, self.committed = [], 0, 0

    async def lock_job(self, decision):
        return (1, None)

    async def replay(self, *a, **k):
        return self.replayed

    async def read_plan(self, *a, **k):
        return self.read

    async def record(self, decision, receipt, **k):
        self.recorded.append(receipt)

    async def commit(self):
        self.committed += 1

    async def rollback(self):
        self.rolled_back += 1


def _activate(tx):
    use_case = ApproveActivatePlanUseCase(SimpleNamespace(), SimpleNamespace(), tx)

    async def approved(decision):
        return SimpleNamespace(patient_id=1, plan_id=5)

    async def delivered(request):
        return SimpleNamespace(plan_id=5, patient_id=1, delivered_at=_AT, visibility_max_phase=1, replayed=False)

    use_case._approval.execute = approved
    use_case._delivery.execute = delivered
    decision = ApprovalDecision(job_id="job-1", doctor_id=7, clinic_id=11,
                                kind=ApprovalDecisionKind.APPROVE, expected_edit_count=3)
    return asyncio.run(use_case.execute(decision, expected_patient_id=1))


BAD = {
    "activated_below_reviewed": {"activated_edit_count": 2},
    "activated_above_reviewed": {"activated_edit_count": 999},
    "unsupported_language": {"output_language": "xx-invalid"},
    "no_language": {"output_language": ""},
}


@pytest.mark.parametrize("case", sorted(BAD))
def test_a_contradictory_receipt_is_never_recorded_and_the_activation_rolls_back(case):
    tx = _Tx(read=replace(_GOOD, **BAD[case]))
    with pytest.raises(JobNotApprovable) as refused:
        _activate(tx)
    assert refused.value.reason == "ACTIVATION_RECEIPT_MISMATCH"
    assert tx.recorded == [] and tx.rolled_back == 1 and tx.committed == 0


@pytest.mark.parametrize("case", sorted(BAD))
def test_a_contradictory_stored_receipt_is_not_replayed_as_delivery(case):
    tx = _Tx(replayed=replace(_GOOD, replayed=True, **BAD[case]))
    with pytest.raises(JobNotApprovable) as refused:
        _activate(tx)
    assert refused.value.reason == "ACTIVATION_RECEIPT_MISMATCH"
    assert tx.committed == 0


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_the_reviewed_revision_in_a_plan_language_is_recorded_and_returned(language):
    from app.features.plan_generation.application.activate_use_case import receipt_contract_problem

    tx = _Tx(read=replace(_GOOD, output_language=language))
    outcome = _activate(tx)
    assert outcome.receipt.activated_edit_count == outcome.receipt.reviewed_edit_count == 3
    assert tx.recorded == [outcome.receipt] and tx.committed == 1
    assert receipt_contract_problem(outcome.receipt) is None


def test_the_response_schema_names_the_plan_languages():
    from app.features.plan_generation.api.schemas import ApproveActivateResponse

    body = dict(job_id="job-1", plan_id=5, patient_id=1, version_number=1.1, reviewed_edit_count=3,
                activated_edit_count=3, approved_at=_AT.isoformat(), delivered_at=_AT.isoformat(),
                visibility_max_phase=1, output_language="uz-cyrl", replayed=False)
    assert ApproveActivateResponse(**body).output_language == "uz-cyrl"
    with pytest.raises(ValidationError):
        ApproveActivateResponse(**{**body, "output_language": "xx-invalid"})
    schema = ApproveActivateResponse.model_json_schema()["properties"]["output_language"]
    assert sorted(schema["enum"]) == ["en", "ru", "uz", "uz-cyrl"]


def test_the_activation_read_refuses_a_stored_receipt_for_another_revision(monkeypatch):
    from tests.features.plan_generation.api import review_route_harness as harness
    from app.features.plan_generation.infrastructure import activation_transaction

    stored = {"receipt": replace(_GOOD, activated_edit_count=4, replayed=True)}

    async def get(self, **kwargs):
        return stored["receipt"]

    monkeypatch.setattr(activation_transaction.SqlActivationTransaction, "get", get)
    client, factory = harness.build(monkeypatch)
    harness.add_job(factory, job_id="job-1", result=harness.plan(), status="approved")
    refused = client.get("/api/plans/jobs/job-1/activation")
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "ACTIVATION_RECEIPT_MISMATCH"

    stored["receipt"] = replace(_GOOD, replayed=True)
    answered = client.get("/api/plans/jobs/job-1/activation")
    assert answered.status_code == 200, answered.text
    assert (answered.json()["reviewed_edit_count"], answered.json()["activated_edit_count"]) == (3, 3)
