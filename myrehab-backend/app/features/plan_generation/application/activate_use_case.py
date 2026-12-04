"""A doctor's approval and patient activation are one durable operation."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.core.db_retry import is_deadlock
from app.features.plan_generation.application.approval_use_case import (
    ApprovePlanUseCase,
    DeliverPlanUseCase,
)
from app.features.plan_generation.application.ports import JobRepo, PlanWriter
from app.features.plan_generation.domain import (
    ApprovalDecision,
    ApprovalDecisionKind,
    DeliveryOutcome,
    DeliveryRequest,
    JobNotApprovable,
    JobNotFound,
)


@dataclass(frozen=True)
class ActivationReceipt:
    job_id: str
    plan_id: int
    patient_id: int
    version_number: float
    reviewed_edit_count: int
    activated_edit_count: int
    approved_at: datetime
    delivered_at: datetime
    output_language: str
    visibility_max_phase: int = 1
    replayed: bool = False


@dataclass(frozen=True)
class ActivationOutcome:
    receipt: ActivationReceipt
    delivery: DeliveryOutcome


class ActivationTransaction(Protocol):
    """Every method shares the session used by the supplied repository/writer."""

    async def lock_job(
        self, decision: ApprovalDecision
    ) -> tuple[int | None, int | None] | None: ...
    async def replay(
        self,
        decision: ApprovalDecision,
        *,
        patient_id: int,
        plan_id: int | None,
        request_digest: str,
    ) -> ActivationReceipt | None: ...
    async def read_plan(
        self, decision: ApprovalDecision, *, patient_id: int, plan_id: int
    ) -> ActivationReceipt: ...
    async def record(
        self, decision: ApprovalDecision, receipt: ActivationReceipt, *, request_digest: str
    ) -> None: ...
    async def commit(self) -> None: ...
    async def rollback(self) -> None: ...


def activation_request_digest(decision: ApprovalDecision, patient_id: int) -> str:
    """Bind the explicit review decisions; no clinical text enters the receipt."""
    body = {
        "job_id": decision.job_id,
        "doctor_id": decision.doctor_id,
        "clinic_id": decision.clinic_id,
        "patient_id": patient_id,
        "reviewed_edit_count": decision.expected_edit_count,
        "critical_safety_acknowledged": decision.critical_safety_acknowledged,
        "media_accepted_without_video": sorted(set(decision.media_accepted_without_video)),
        "finding_dispositions": sorted(
            (
                {
                    "finding_id": row.get("finding_id"),
                    "disposition": row.get("disposition"),
                    "note": row.get("note"),
                }
                for row in decision.finding_dispositions
            ),
            key=lambda row: str(row["finding_id"]),
        ),
        "note": decision.note,
    }
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class ApproveActivatePlanUseCase:
    def __init__(self, jobs: JobRepo, writer: PlanWriter, transaction: ActivationTransaction):
        self._approval = ApprovePlanUseCase(jobs, writer)
        self._delivery = DeliverPlanUseCase(writer)
        self._tx = transaction

    async def execute(
        self, decision: ApprovalDecision, *, expected_patient_id: int
    ) -> ActivationOutcome:
        if (
            decision.kind is not ApprovalDecisionKind.APPROVE
            or decision.expected_edit_count is None
        ):
            raise JobNotApprovable("Approval and activation require an explicit reviewed revision.")
        digest = activation_request_digest(decision, expected_patient_id)
        for attempt in range(3):
            try:
                locked = await self._tx.lock_job(decision)
                if locked is None:
                    raise JobNotFound(
                        "The plan generation job was not found in this doctor's clinic."
                    )
                patient_id, prior_plan_id = locked
                if patient_id != expected_patient_id:
                    raise JobNotApprovable("This job does not belong to the patient you reviewed.")
                receipt = await self._tx.replay(
                    decision,
                    patient_id=patient_id,
                    plan_id=prior_plan_id,
                    request_digest=digest,
                )
                if receipt is not None:
                    await self._tx.commit()  # Release the row lock; no new clinical writes.
                    return ActivationOutcome(
                        receipt,
                        DeliveryOutcome(
                            plan_id=receipt.plan_id,
                            patient_id=receipt.patient_id,
                            delivered_at=receipt.delivered_at,
                            visibility_max_phase=receipt.visibility_max_phase,
                            replayed=True,
                        ),
                    )
                approved = await self._approval.execute(decision)
                if approved.patient_id != expected_patient_id:
                    raise JobNotApprovable("The persisted plan belongs to a different patient.")
                delivery = await self._delivery.execute(
                    DeliveryRequest(
                        plan_id=approved.plan_id,
                        doctor_id=decision.doctor_id,
                        clinic_id=decision.clinic_id,
                    )
                )
                receipt = await self._tx.read_plan(
                    decision,
                    patient_id=expected_patient_id,
                    plan_id=approved.plan_id,
                )
                await self._tx.record(decision, receipt, request_digest=digest)
                await self._tx.commit()
                return ActivationOutcome(receipt, delivery)
            except BaseException as exc:
                # Cancellation, an activation gate, a task insert failure and a
                # lost receipt write must all undo the approval as well.
                await self._tx.rollback()
                if isinstance(exc, Exception) and is_deadlock(exc) and attempt < 2:
                    await asyncio.sleep(0.05 * (attempt + 1))
                    continue
                raise
        raise AssertionError("Unreachable activation retry state")
