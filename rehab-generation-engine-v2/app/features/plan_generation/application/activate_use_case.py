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
from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal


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


RECEIPT_LANGUAGES: tuple[str, ...] = ("en", "ru", "uz", "uz-cyrl")
"""The languages a delivered plan is written in: PlanLanguage values, which
plan_writer stores in rehab_plans.output_language (the displayed presentation
language, or PlanLanguage.from_str of the request). api/schemas.py
ApproveActivateResponse declares the same set."""


def receipt_contract_problem(receipt: ActivationReceipt) -> str | None:
    """Why a receipt does not prove that the REVIEWED revision was delivered, or None.

    THE RELATIONSHIP THE ENGINE DEFINES (independent audit ASTRA-04). Approval
    refuses unless the job's revision is the one the doctor reviewed
    (STALE_REVISION), and it records the doctor's own review decisions with
    `counts_as_edit=False` (approval_use_case: "the record OF the review, not
    a change TO the reviewed plan"; job_repo.update_result). Nothing else may
    write the job between approval and the receipt. So the activated revision
    IS the reviewed revision: any other value is a receipt for some other
    plan, and is never reported as delivery of this one.
    """
    if receipt.activated_edit_count != receipt.reviewed_edit_count:
        return "activated_edit_count"
    if receipt.output_language not in RECEIPT_LANGUAGES:
        return "output_language"
    return None


def require_bound_receipt(receipt: ActivationReceipt) -> ActivationReceipt:
    """The receipt, or ACTIVATION_RECEIPT_MISMATCH: never a delivery of another revision."""
    if receipt_contract_problem(receipt) is not None:
        raise JobNotApprovable(
            "The activation receipt does not bind the reviewed revision.",
            reason=ApprovalRefusal.ACTIVATION_RECEIPT_MISMATCH,
        )
    return receipt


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
            raise JobNotApprovable(
                "Approval and activation require an explicit reviewed revision.",
                reason=ApprovalRefusal.REVIEWED_REVISION_REQUIRED,
            )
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
                    raise JobNotApprovable(
                        "This job does not belong to the patient you reviewed.",
                        reason=ApprovalRefusal.PATIENT_MISMATCH,
                    )
                receipt = await self._tx.replay(
                    decision,
                    patient_id=patient_id,
                    plan_id=prior_plan_id,
                    request_digest=digest,
                )
                if receipt is not None:
                    require_bound_receipt(receipt)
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
                    raise JobNotApprovable(
                        "The persisted plan belongs to a different patient.",
                        reason=ApprovalRefusal.PATIENT_MISMATCH,
                    )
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
                # Never recorded or reported unless it is the reviewed revision:
                # the refusal rolls the approval back with everything else.
                require_bound_receipt(receipt)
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
