"""SQL transaction and restart-safe, tenant-scoped activation replay."""

from __future__ import annotations

from dataclasses import replace

from sqlalchemy.orm import Session

from app.core.db_thread import db_in_thread
from app.domain.plan.lifecycle import PATIENT_VISIBLE_STATUSES
from app.features.plan_generation.application.activate_use_case import ActivationReceipt
from app.features.plan_generation.domain import (
    ApprovalDecision,
    ApprovalDecisionKind,
    JobNotApprovable,
)
from app.features.plan_generation.domain.approval_refusals import ApprovalRefusal
from app.models.plan_activation_receipt import PlanActivationReceipt
from app.models.plan_generation_job import PlanGenerationJob
from app.models.rehab_plan import RehabPlan

# Delivered, active, paused, completed: every state at or past delivery. A plan
# the patient has started still reached them.
_REACHED_THE_PATIENT = frozenset(status.value for status in PATIENT_VISIBLE_STATUSES)


class SqlActivationTransaction:
    def __init__(self, db: Session):
        self._db = db

    async def get(self, *, job_id: str, doctor_id: int, clinic_id: int) -> ActivationReceipt | None:
        """Read the exact durable result after refresh, without taking a write lock."""

        def read():
            row = (
                self._db.query(PlanActivationReceipt)
                .join(
                    PlanGenerationJob,
                    PlanGenerationJob.id == PlanActivationReceipt.job_id,
                )
                .filter(
                    PlanActivationReceipt.job_id == job_id,
                    PlanActivationReceipt.doctor_id == doctor_id,
                    PlanActivationReceipt.clinic_id == clinic_id,
                    PlanGenerationJob.doctor_id == doctor_id,
                    PlanGenerationJob.clinic_id == clinic_id,
                    PlanGenerationJob.patient_id == PlanActivationReceipt.patient_id,
                    PlanGenerationJob.plan_id == PlanActivationReceipt.plan_id,
                )
                .first()
            )
            if row is None:
                return self._legacy_receipt(job_id=job_id, doctor_id=doctor_id, clinic_id=clinic_id)
            decision = ApprovalDecision(
                job_id=job_id,
                doctor_id=doctor_id,
                clinic_id=clinic_id,
                kind=ApprovalDecisionKind.APPROVE,
                expected_edit_count=row.reviewed_edit_count,
            )
            persisted = self._read_plan(decision, patient_id=row.patient_id, plan_id=row.plan_id)
            if (
                persisted.version_number != row.version_number
                or persisted.activated_edit_count != row.activated_edit_count
            ):
                raise JobNotApprovable(
                    "The activated plan version no longer matches its receipt.",
                    reason=ApprovalRefusal.ACTIVATION_RECEIPT_MISMATCH,
                )
            return ActivationReceipt(
                job_id=row.job_id,
                plan_id=row.plan_id,
                patient_id=row.patient_id,
                version_number=row.version_number,
                reviewed_edit_count=row.reviewed_edit_count,
                activated_edit_count=row.activated_edit_count,
                approved_at=row.approved_at,
                delivered_at=row.delivered_at,
                output_language=row.output_language,
                replayed=True,
            )

        return await db_in_thread(read)

    def _legacy_receipt(
        self, *, job_id: str, doctor_id: int, clinic_id: int
    ) -> ActivationReceipt | None:
        """A plan approved and delivered through the legacy two-step routes (the
        mobile app) has no activation receipt; the doctor still needs to see
        that it reached the patient (program C7). Approved but undelivered
        answers None: nothing has reached the patient yet."""
        job = (
            self._db.query(
                PlanGenerationJob.patient_id,
                PlanGenerationJob.plan_id,
                PlanGenerationJob.edit_count,
            )
            .filter(
                PlanGenerationJob.id == job_id,
                PlanGenerationJob.doctor_id == doctor_id,
                PlanGenerationJob.clinic_id == clinic_id,
                PlanGenerationJob.status == "approved",
                PlanGenerationJob.plan_id.isnot(None),
            )
            .first()
        )
        if job is None or job.patient_id is None:
            return None
        decision = ApprovalDecision(
            job_id=job_id,
            doctor_id=doctor_id,
            clinic_id=clinic_id,
            kind=ApprovalDecisionKind.APPROVE,
            expected_edit_count=int(job.edit_count or 0),
        )
        try:
            receipt = self._read_plan(decision, patient_id=job.patient_id, plan_id=job.plan_id)
        except JobNotApprovable:
            return None
        return replace(receipt, replayed=True)

    async def lock_job(self, decision: ApprovalDecision) -> tuple[int | None, int | None] | None:
        def read():
            row = (
                self._db.query(PlanGenerationJob)
                .filter(
                    PlanGenerationJob.id == decision.job_id,
                    PlanGenerationJob.doctor_id == decision.doctor_id,
                    PlanGenerationJob.clinic_id == decision.clinic_id,
                )
                .populate_existing()
                .with_for_update()
                .first()
            )
            return (row.patient_id, row.plan_id) if row is not None else None

        return await db_in_thread(read)

    async def replay(
        self,
        decision: ApprovalDecision,
        *,
        patient_id: int,
        plan_id: int | None,
        request_digest: str,
    ) -> ActivationReceipt | None:
        def read():
            row = (
                self._db.query(PlanActivationReceipt)
                .filter(
                    PlanActivationReceipt.job_id == decision.job_id,
                    PlanActivationReceipt.doctor_id == decision.doctor_id,
                    PlanActivationReceipt.clinic_id == decision.clinic_id,
                    PlanActivationReceipt.patient_id == patient_id,
                )
                .first()
            )
            if row is None:
                return None
            if (
                row.plan_id != plan_id
                or row.request_digest != request_digest
                or row.reviewed_edit_count != decision.expected_edit_count
            ):
                raise JobNotApprovable(
                    "This job was already activated with a different reviewed decision.",
                    reason=ApprovalRefusal.ACTIVATION_DECISION_CONFLICT,
                )
            # A receipt is never an instruction to activate a different or
            # modified plan. Check its exact durable target on every retry.
            persisted = self._read_plan(decision, patient_id=patient_id, plan_id=row.plan_id)
            if (
                persisted.version_number != row.version_number
                or persisted.activated_edit_count != row.activated_edit_count
            ):
                raise JobNotApprovable(
                    "The activated plan version no longer matches its receipt.",
                    reason=ApprovalRefusal.ACTIVATION_RECEIPT_MISMATCH,
                )
            return ActivationReceipt(
                job_id=row.job_id,
                plan_id=row.plan_id,
                patient_id=row.patient_id,
                version_number=row.version_number,
                reviewed_edit_count=row.reviewed_edit_count,
                activated_edit_count=row.activated_edit_count,
                approved_at=row.approved_at,
                delivered_at=row.delivered_at,
                output_language=row.output_language,
                replayed=True,
            )

        return await db_in_thread(read)

    def _read_plan(
        self, decision: ApprovalDecision, *, patient_id: int, plan_id: int
    ) -> ActivationReceipt:
        # Select scalar columns: raw SQL writes need no ORM identity-map refresh,
        # and clinical encrypted columns need not be loaded for a receipt.
        row = (
            self._db.query(
                RehabPlan.version_number,
                RehabPlan.approved_at,
                RehabPlan.delivered_at,
                RehabPlan.output_language,
                RehabPlan.status,
                RehabPlan.is_approved,
                RehabPlan.approved_by_id,
                PlanGenerationJob.edit_count.label("activated_edit_count"),
            )
            .join(PlanGenerationJob, PlanGenerationJob.id == decision.job_id)
            .filter(
                PlanGenerationJob.patient_id == patient_id,
                PlanGenerationJob.doctor_id == decision.doctor_id,
                PlanGenerationJob.clinic_id == decision.clinic_id,
                PlanGenerationJob.plan_id == plan_id,
                RehabPlan.id == plan_id,
                RehabPlan.patient_id == patient_id,
                RehabPlan.doctor_id == decision.doctor_id,
                RehabPlan.clinic_id == decision.clinic_id,
            )
            .first()
        )
        if (
            row is None
            or row.status not in _REACHED_THE_PATIENT
            or not row.is_approved
            or row.approved_by_id != decision.doctor_id
            or row.approved_at is None
            or row.delivered_at is None
        ):
            raise JobNotApprovable(
                "The reviewed plan was not both approved and activated.",
                reason=ApprovalRefusal.ACTIVATION_INCOMPLETE,
            )
        return ActivationReceipt(
            job_id=decision.job_id,
            plan_id=plan_id,
            patient_id=patient_id,
            version_number=float(row.version_number),
            reviewed_edit_count=decision.expected_edit_count,
            activated_edit_count=int(row.activated_edit_count or 0),
            approved_at=row.approved_at,
            delivered_at=row.delivered_at,
            output_language=row.output_language or "",
        )

    async def read_plan(
        self, decision: ApprovalDecision, *, patient_id: int, plan_id: int
    ) -> ActivationReceipt:
        return await db_in_thread(
            lambda: self._read_plan(decision, patient_id=patient_id, plan_id=plan_id)
        )

    async def record(
        self, decision: ApprovalDecision, receipt: ActivationReceipt, *, request_digest: str
    ) -> None:
        def write():
            self._db.add(
                PlanActivationReceipt(
                    job_id=receipt.job_id,
                    plan_id=receipt.plan_id,
                    patient_id=receipt.patient_id,
                    doctor_id=decision.doctor_id,
                    clinic_id=decision.clinic_id,
                    reviewed_edit_count=receipt.reviewed_edit_count,
                    activated_edit_count=receipt.activated_edit_count,
                    request_digest=request_digest,
                    version_number=receipt.version_number,
                    approved_at=receipt.approved_at,
                    delivered_at=receipt.delivered_at,
                    output_language=receipt.output_language,
                )
            )
            self._db.flush()

        await db_in_thread(write)

    async def commit(self) -> None:
        await db_in_thread(self._db.commit)

    async def rollback(self) -> None:
        await db_in_thread(self._db.rollback)
