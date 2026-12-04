"""Patient identity matching — v7 sections 27 and 76.

    "NEVER AUTO-MERGE UNCERTAIN RECORDS. High-risk identity conflicts require
     human review."   /   "uncertain identity must never auto-merge"

THE ONE RULE EVERYTHING ELSE SERVES

`find_candidates` produces SUGGESTIONS. It cannot merge. Merging lives in a
separate function that requires an actor and a reason, and refuses to run on a
candidate that has not been reviewed unless that candidate came from a
deterministic identifier match on a named authority.

There is deliberately no "score high enough to merge automatically" path. A
probabilistic score of 0.99 and a score of 0.60 take exactly the same route: a
person looks. That is not caution for its own sake — two people who share a
name, a birth year and a district are common, and merging their records is not
detectable afterwards from the merged record alone.

WHAT IS COMPARED

Hashes, never decrypted values:

    phone_hash        strong    a shared phone is usually a shared person, but
                                families share numbers, so it is not decisive
    full_name_hash    moderate  common names collide constantly
    date_of_birth     moderate  1-in-365 by itself
    external code     strong    only within the SAME assigning authority

An identifier match (national id / MRN + authority) is deterministic and is the
only thing that may auto-LINK — and a link is still not a merge.

CONFLICTS ARE EVIDENCE TOO

A candidate records what DISAGREED as well as what matched. Two records with the
same name and different dates of birth are more likely two people than one, and
a reviewer needs to see that rather than a score that quietly averaged it away.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.patient import Patient
from app.models.patient_identity import (
    CANDIDATE_AUTO_LINKED,
    CANDIDATE_MERGED,
    CANDIDATE_PENDING,
    CANDIDATE_REJECTED,
    METHOD_DETERMINISTIC,
    METHOD_PROBABILISTIC,
    PatientIdentifier,
    PatientMatchCandidate,
    PatientMergeLog,
)
from app.models.user import User

logger = logging.getLogger(__name__)

# Attribute weights. Explicit and inspectable rather than hidden in a formula:
# a reviewer, and a regulator, must be able to see why a pair scored what it did.
WEIGHT_PHONE = Decimal("0.45")
WEIGHT_NAME = Decimal("0.30")
WEIGHT_DOB = Decimal("0.25")

# Below this a pair is not worth a human's attention. This is a NOISE floor —
# it is not, and must never become, an auto-merge threshold.
REVIEW_FLOOR = Decimal("0.30")


class IdentityError(ValueError):
    """A refused identity operation — usually a safety refusal, not a bug."""


@dataclass
class Candidate:
    patient_a_id: int
    patient_b_id: int
    method: str
    score: Decimal
    matched_on: list[str]
    conflicts: list[str]


def _ordered(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def _compare(left: Patient, right: Patient, db: Session) -> tuple[Decimal, list[str], list[str]]:
    """Score a pair, and record what agreed and what did not."""
    matched: list[str] = []
    conflicts: list[str] = []
    score = Decimal("0")

    lu = db.query(User).filter(User.id == left.user_id).first() if left.user_id else None
    ru = db.query(User).filter(User.id == right.user_id).first() if right.user_id else None

    if lu is not None and ru is not None:
        if lu.phone_hash and ru.phone_hash:
            if lu.phone_hash == ru.phone_hash:
                score += WEIGHT_PHONE
                matched.append("phone")
            else:
                conflicts.append("phone")
        if lu.full_name_hash and ru.full_name_hash:
            if lu.full_name_hash == ru.full_name_hash:
                score += WEIGHT_NAME
                matched.append("full_name")
            else:
                conflicts.append("full_name")

    ldob = getattr(left, "date_of_birth", None)
    rdob = getattr(right, "date_of_birth", None)
    if ldob and rdob:
        if ldob == rdob:
            score += WEIGHT_DOB
            matched.append("date_of_birth")
        else:
            # Two records agreeing on name but differing on birth date are more
            # likely two people. The reviewer must see this.
            conflicts.append("date_of_birth")

    return score, matched, conflicts


def find_candidates(
    db: Session, *, patient_id: int, clinic_id: int | None = None
) -> list[Candidate]:
    """Suggest records that may be the same person. Never acts on them."""
    subject = db.query(Patient).filter(Patient.id == patient_id).first()
    if subject is None:
        raise IdentityError(f"patient {patient_id} not found")

    results: list[Candidate] = []
    seen: set[tuple[int, int]] = set()

    # 1. Deterministic: a shared identifier within the SAME assigning authority.
    subject_ids = (
        db.query(PatientIdentifier)
        .filter(
            PatientIdentifier.patient_id == patient_id,
            PatientIdentifier.is_active.is_(True),
        )
        .all()
    )
    for ident in subject_ids:
        peers = (
            db.query(PatientIdentifier)
            .filter(
                PatientIdentifier.system == ident.system,
                PatientIdentifier.value_hash == ident.value_hash,
                PatientIdentifier.assigning_authority == ident.assigning_authority,
                PatientIdentifier.patient_id != patient_id,
                PatientIdentifier.is_active.is_(True),
            )
            .all()
        )
        for peer in peers:
            pair = _ordered(patient_id, peer.patient_id)
            if pair in seen:
                continue
            seen.add(pair)
            other = db.query(Patient).filter(Patient.id == peer.patient_id).first()
            _score, matched, conflicts = (
                _compare(subject, other, db) if other else (Decimal("0"), [], [])
            )
            results.append(
                Candidate(
                    patient_a_id=pair[0],
                    patient_b_id=pair[1],
                    method=METHOD_DETERMINISTIC,
                    score=Decimal("1.0"),
                    matched_on=[f"identifier:{ident.system}"] + matched,
                    conflicts=conflicts,
                )
            )

    # 2. Probabilistic: demographic agreement across the same clinic scope.
    q = db.query(Patient).filter(Patient.id != patient_id)
    if clinic_id is not None:
        q = q.filter(Patient.clinic_id == clinic_id)
    for other in q.all():
        pair = _ordered(patient_id, other.id)
        if pair in seen:
            continue
        score, matched, conflicts = _compare(subject, other, db)
        if score < REVIEW_FLOOR or not matched:
            continue
        seen.add(pair)
        results.append(
            Candidate(
                patient_a_id=pair[0],
                patient_b_id=pair[1],
                method=METHOD_PROBABILISTIC,
                score=score,
                matched_on=matched,
                conflicts=conflicts,
            )
        )

    results.sort(key=lambda c: c.score, reverse=True)
    return results


def record_candidates(db: Session, candidates: list[Candidate]) -> list[PatientMatchCandidate]:
    """Persist suggestions for review.

    A deterministic identifier match is recorded as `auto_linked` — the system
    is confident these are the same person because an authority said so — but
    that is a LINK, not a merge. Everything probabilistic waits for a human.
    """
    rows: list[PatientMatchCandidate] = []
    for c in candidates:
        existing = (
            db.query(PatientMatchCandidate)
            .filter(
                PatientMatchCandidate.patient_a_id == c.patient_a_id,
                PatientMatchCandidate.patient_b_id == c.patient_b_id,
            )
            .first()
        )
        if existing is not None:
            rows.append(existing)
            continue
        row = PatientMatchCandidate(
            patient_a_id=c.patient_a_id,
            patient_b_id=c.patient_b_id,
            method=c.method,
            score=c.score,
            matched_on=c.matched_on,
            conflicts=c.conflicts or [],
            status=(
                CANDIDATE_AUTO_LINKED if c.method == METHOD_DETERMINISTIC else CANDIDATE_PENDING
            ),
        )
        db.add(row)
        rows.append(row)
    db.flush()
    return rows


def review_queue(db: Session, *, clinic_id: int | None = None) -> list[PatientMatchCandidate]:
    """Possible matches awaiting a human decision."""
    q = db.query(PatientMatchCandidate).filter(PatientMatchCandidate.status == CANDIDATE_PENDING)
    rows = q.order_by(PatientMatchCandidate.score.desc()).all()
    if clinic_id is None:
        return rows
    ids = {p.id for p in db.query(Patient.id).filter(Patient.clinic_id == clinic_id).all()}
    return [r for r in rows if r.patient_a_id in ids or r.patient_b_id in ids]


def reject(
    db: Session, *, candidate: PatientMatchCandidate, actor_id: int, reason: str
) -> PatientMatchCandidate:
    """Record that a reviewer decided these are DIFFERENT people.

    Kept rather than deleted: without it the same pair is re-suggested forever
    and a reviewer eventually stops reading them.
    """
    if not reason or not reason.strip():
        raise IdentityError("a rejection must carry a reason")
    candidate.status = CANDIDATE_REJECTED
    candidate.reviewed_by = actor_id
    candidate.reviewed_at = datetime.now(timezone.utc)
    candidate.decision_reason = reason.strip()
    db.flush()
    return candidate


def merge(
    db: Session,
    *,
    candidate: PatientMatchCandidate,
    surviving_patient_id: int,
    actor_id: int,
    reason: str,
) -> PatientMergeLog:
    """Execute a reviewed merge decision.

    Refuses on an unreviewed probabilistic candidate. That refusal IS the
    requirement — "uncertain identity must never auto-merge" is only true if the
    code path that merges cannot be reached without a person.
    """
    if not reason or not reason.strip():
        raise IdentityError("a merge must carry a reason")
    if candidate.status == CANDIDATE_MERGED:
        raise IdentityError("this candidate has already been merged")
    if candidate.status == CANDIDATE_REJECTED:
        raise IdentityError("this pair was reviewed and rejected as different people")
    if candidate.method == METHOD_PROBABILISTIC and candidate.reviewed_by is None:
        raise IdentityError(
            "a probabilistic match cannot be merged without human review, whatever its score"
        )
    if surviving_patient_id not in (candidate.patient_a_id, candidate.patient_b_id):
        raise IdentityError("the surviving patient must be one of the two in the candidate")

    merged_id = (
        candidate.patient_b_id
        if surviving_patient_id == candidate.patient_a_id
        else candidate.patient_a_id
    )
    merged = db.query(Patient).filter(Patient.id == merged_id).first()
    if merged is None:
        raise IdentityError(f"patient {merged_id} not found")

    # Enough to put it back. An incorrect merge of two people must be undoable
    # without reconstructing from backups.
    restore = {
        "patient_id": merged.id,
        "clinic_id": merged.clinic_id,
        "user_id": merged.user_id,
        "enrollment_status": merged.enrollment_status,
    }

    merged.enrollment_status = "merged"
    log = PatientMergeLog(
        surviving_patient_id=surviving_patient_id,
        merged_patient_id=merged_id,
        candidate_id=candidate.id,
        merged_by=actor_id,
        reason=reason.strip(),
        restore_payload=restore,
    )
    db.add(log)
    candidate.status = CANDIDATE_MERGED
    candidate.reviewed_by = actor_id
    candidate.reviewed_at = datetime.now(timezone.utc)
    candidate.decision_reason = reason.strip()
    db.flush()
    return log


def unmerge(
    db: Session, *, merge_log: PatientMergeLog, actor_id: int, reason: str
) -> PatientMergeLog:
    """Reverse a merge, restoring the merged record's own identity."""
    if not reason or not reason.strip():
        raise IdentityError("an unmerge must carry a reason")
    if merge_log.unmerged_at is not None:
        raise IdentityError("this merge has already been reversed")

    payload = merge_log.restore_payload or {}
    merged = db.query(Patient).filter(Patient.id == merge_log.merged_patient_id).first()
    if merged is None:
        raise IdentityError("the merged patient record no longer exists")

    merged.enrollment_status = payload.get("enrollment_status") or "active"
    merge_log.unmerged_by = actor_id
    merge_log.unmerged_at = datetime.now(timezone.utc)
    merge_log.unmerge_reason = reason.strip()

    candidate = (
        db.query(PatientMatchCandidate)
        .filter(PatientMatchCandidate.id == merge_log.candidate_id)
        .first()
    )
    if candidate is not None:
        # Back to pending: the pair is unresolved again, not "known different".
        candidate.status = CANDIDATE_PENDING
        candidate.decision_reason = f"merge reversed: {reason.strip()}"
    db.flush()
    return merge_log


def to_dict(candidate: PatientMatchCandidate) -> dict:
    return {
        "id": candidate.id,
        "patient_a_id": candidate.patient_a_id,
        "patient_b_id": candidate.patient_b_id,
        "method": candidate.method,
        "score": float(candidate.score) if candidate.score is not None else None,
        "matched_on": candidate.matched_on or [],
        "conflicts": candidate.conflicts or [],
        "status": candidate.status,
        "reviewed_by": candidate.reviewed_by,
        "decision_reason": candidate.decision_reason,
        "requires_human_review": candidate.status == CANDIDATE_PENDING,
    }
