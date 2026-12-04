"""Close proven historical dispatch uncertainty without authorizing clinical replay.

Only the privileged CLI writes this append-only event. Readers revalidate its
complete proof; a stale event or an unknown physical call never releases intent.
No checkpoint, output, error, usage or queue state is changed.

Two proofs. A completed receipt for every uncertain dispatch (version 1,
unchanged). Or, with an operator's reason, ABANDONMENT (version 2): each
uncertain dispatch's reserved calls ended without an answer - cancelled, timed
out, or never finalised and past the moment they could be in flight - so they
are settled as possibly billed and never replayed.
"""
from __future__ import annotations

import hashlib
import json
import re

from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob

EVENT = "historical_dispatch_settled"


class SettlementRefused(ValueError):
    pass


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":")).encode()).hexdigest()


# An operator's reason is technical text kept on the append-only event: never
# clinical or personal detail, so no free script beyond this set.
_REASON = re.compile(r"[A-Za-z0-9 _.,:;()/#@'+-]{12,300}")


def receipt_proof(db, job, *, abandon_reason=None, now=None):
    """Conservative receipt proof, independent of today's policy.

    Without `abandon_reason`: every physical call is a completed receipt.
    Unknown/error-only receipts are unsupported, and a schema-invalid completed
    body is left for separate reconciliation, never declared free.

    With it: an uncertain dispatch whose reserved calls all ended without an
    answer is ABANDONED. A call still `pending` qualifies only once it can no
    longer be in flight; a completed answer is still proven exactly.
    """
    from datetime import datetime, timezone

    from app.features.plan_generation.application.llm_functions import answer_schema_violations
    from app.features.plan_generation.application.generation_condition import episode_call_floors
    from .unresolved_dispatch import in_flight_until

    abandoning = abandon_reason is not None
    if abandoning and not (isinstance(abandon_reason, str) and _REASON.fullmatch(abandon_reason)):
        raise SettlementRefused("abandon_reason_required")

    doc = job.candidate_checkpoint_json
    if job.status not in {"failed", "cancelled"} or not isinstance(doc, dict):
        raise SettlementRefused("terminal_checkpoint_required")
    identity, entries = doc.get("identity"), doc.get("entries")
    expected = {"job_id": job.id, "patient_id": job.patient_id,
                "clinic_id": job.clinic_id, "doctor_id": job.doctor_id,
                "request_hash": job.request_hash, "contract": "candidate-checkpoint/v1"}
    if (not job.patient_id or not isinstance(identity, dict)
            or any(identity.get(k) != v for k, v in expected.items())
            or not identity.get("policy_hash") or not identity.get("contract_hash")
            or not isinstance(entries, dict)):
        raise SettlementRefused("historical_identity_mismatch")
    calls = db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == job.id).order_by(
        PlanGenerationCall.id).all()
    if not abandoning:
        if not calls or any(c.outcome != "completed" or not isinstance(c.response_json, dict)
                            for c in calls):
            raise SettlementRefused("physical_receipt_unresolved")
    else:
        moment = now or datetime.now(timezone.utc)
        if any(c.outcome == "completed" and not isinstance(c.response_json, dict) for c in calls):
            raise SettlementRefused("physical_receipt_unresolved")
        for c in calls:
            until = in_flight_until(c.started_at, c.deadline_s)
            if c.outcome == "pending" and (until is None or moment < until):
                raise SettlementRefused("physical_receipt_in_flight")
    uncertain, covered, abandoned = [], set(), []
    floors = sorted(set([0, *episode_call_floors(db, job.id)]))
    for key, record in entries.items():
        if not isinstance(key, str) or not key.startswith("llm:"):
            continue
        if not isinstance(record, dict):
            raise SettlementRefused("invalid_checkpoint_record")
        if record.get("state") not in {"pending", "interrupted", "complete"}:
            continue
        if record.get("state") != "complete":
            uncertain.append(key)
        # Legacy inline completed responses carry no physical reference. They
        # cannot prove another row completed, but do not erase a matching receipt.
        if record.get("state") == "complete" and not record.get("prompt_sha"):
            continue
        stage, prompt, schema = record.get("stage"), record.get("prompt_sha"), record.get("schema")
        floor = record.get("episode_floor")
        direct_id = record.get("call_id")
        direct_completed = record.get("state") == "complete" and type(direct_id) is int
        if (not isinstance(stage, str) or not key.startswith("llm:" + stage + ":")
                or not prompt or not isinstance(schema, dict)
                or (not direct_completed and (type(floor) is not int or floor not in floors))):
            raise SettlementRefused("historical_dispatch_identity_missing")
        ceiling = next((value for value in floors if value > floor), None) if not direct_completed else None
        matches = [c for c in calls if c.stage == stage and c.prompt_sha == prompt
                   and (direct_completed or (c.id > floor and (ceiling is None or c.id <= ceiling)))
                   and (direct_id is None or c.id == direct_id)]
        if abandoning and record.get("state") != "complete":
            answered = [c for c in matches if c.outcome == "completed"]
            if not answered:
                # Reserved, never answered: possibly billed, abandoned. No
                # reservation at all: never sent, nothing to settle.
                abandoned.extend(c.id for c in matches)
                covered.update(c.id for c in matches)
                continue
            if len(answered) != 1 or answer_schema_violations(stage, answered[0].response_json, schema):
                raise SettlementRefused("exact_receipt_not_proven")
            covered.update(c.id for c in matches)
            continue
        if len(matches) != 1 or answer_schema_violations(stage, matches[0].response_json, schema):
            raise SettlementRefused("exact_receipt_not_proven")
        covered.add(matches[0].id)
    if not uncertain or covered != {c.id for c in calls}:
        raise SettlementRefused("orphan_or_missing_dispatch")
    if abandoning and not abandoned:
        raise SettlementRefused("nothing_to_abandon")
    receipts = [{"id": c.id, "stage": c.stage, "prompt_sha": c.prompt_sha,
                 "reservation_token": c.reservation_token, "attempt_no": c.attempt_no,
                 "outcome": c.outcome, "response_hash": _digest(c.response_json)} for c in calls]
    proof = {"version": 1, "checkpoint_hash": _digest(doc),
             "identity_hash": _digest(identity), "receipts_hash": _digest(receipts),
             "receipt_ids": [c.id for c in calls], "replay_authorized": False}
    if abandoning:
        proof.update(version=2, disposition="abandoned_possibly_billed",
                     abandoned_receipt_ids=sorted(abandoned), reason_hash=_digest(abandon_reason))
    return proof


def is_historically_settled(db, job):
    event = db.query(PlanGenerationEvent).populate_existing().filter(
        PlanGenerationEvent.job_id == job.id, PlanGenerationEvent.event_type == EVENT
    ).order_by(PlanGenerationEvent.id.desc()).first()
    if (event is None or not isinstance(event.meta, dict)
            or not event.settlement_db_role or not event.settlement_session_role):
        return False
    try:
        reason = event.meta.get("abandon_reason")
        return event.meta.get("proof") == receipt_proof(db, job, abandon_reason=reason)
    except (SettlementRefused, TypeError, ValueError, KeyError):
        return False


def inspect_or_settle(db, *, job_id, clinic_id, patient_id, doctor_id,
                      operator, expected_proof_hash=None, apply=False, abandon_reason=None):
    """Caller supplies a privileged DB session; commits remain caller-owned.

    `abandon_reason` settles calls that ended without an answer (cancelled,
    timed out) as abandoned, possibly billed; it never authorizes replay.
    """
    from app.services.generation_episode import _lock_patient_for_episode, ACTIVE_EPISODE_JOB_STATUSES

    if not re.fullmatch(r"[A-Za-z0-9_.@-]{1,64}", operator):
        raise SettlementRefused("operator_identifier_required")
    _lock_patient_for_episode(db, patient_id=patient_id)
    job = db.query(PlanGenerationJob).filter(
        PlanGenerationJob.id == job_id, PlanGenerationJob.clinic_id == clinic_id,
        PlanGenerationJob.patient_id == patient_id, PlanGenerationJob.doctor_id == doctor_id,
    ).populate_existing().with_for_update().one_or_none()
    if job is None:
        raise SettlementRefused("job_identity_mismatch")
    # The recorder also locks the job before reserving physical work. Existing
    # pending reservations are refused even if their finalization is still late.
    proof = receipt_proof(db, job, abandon_reason=abandon_reason)
    if db.query(PlanGenerationJob.id).filter(
        PlanGenerationJob.patient_id == patient_id, PlanGenerationJob.clinic_id == clinic_id,
        PlanGenerationJob.id != job_id, PlanGenerationJob.status.in_(ACTIVE_EPISODE_JOB_STATUSES),
    ).first():
        raise SettlementRefused("newer_or_active_intent")
    review_hash = _digest(proof)
    if apply and expected_proof_hash != review_hash:
        raise SettlementRefused("reviewed_proof_changed")
    already = is_historically_settled(db, job)
    if apply and not already:
        meta = {"operator": operator, "proof": proof}
        if abandon_reason is not None:
            meta["abandon_reason"] = abandon_reason
        db.add(PlanGenerationEvent(job_id=job.id, from_state=job.status, to_state=job.status,
                                  event_type=EVENT, meta=meta))
        db.flush()
    return {"proof": proof, "review_hash": review_hash, "applied": bool(apply), "already_settled": already,
            "generation_started": False, "clinical_replay_authorized": False}
