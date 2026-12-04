"""Master Patient Index — v7 sections 27 and 76.

    "Cross-hospital care requires deterministic identifiers where legally
     available, demographic matching, CAREFULLY GOVERNED probabilistic matching,
     duplicate detection, possible-match review, merge/unmerge, aliases/history,
     and audit. NEVER AUTO-MERGE UNCERTAIN RECORDS. High-risk identity conflicts
     require human review."

    "uncertain identity must never auto-merge"  — section 76

WHY THE SCHEMA LOOKS LIKE THIS

Wrong-patient errors are among the most harmful things a clinical system can do,
and an identity system that merges on a good-looking score will eventually merge
two different people. Once merged, two clinical histories are one, and the
damage is not obviously visible afterwards — which is why unmerge has to be
possible and why the decision has to be a person's.

So the model separates three things that a naive design conflates:

    IDENTIFIER      an assigned, authority-backed identity (national id, MRN).
                    Matching on these is deterministic.

    CANDIDATE       a SUGGESTION that two records may be the same person, with
                    its score and exactly what it matched on. A candidate is
                    never itself a merge. `status` starts at `pending_review`
                    and only a human moves it.

    MERGE           an executed decision, recorded with actor, reason and enough
                    detail to reverse. Reversibility is not a convenience: an
                    incorrect merge must be undoable without reconstructing the
                    record from backups.

PHI HANDLING

Matching compares HASHES (`phone_hash`, `full_name_hash`, and the identifier
value hash), never decrypted values. The index can therefore find duplicates
without any component of it holding readable identity.
"""

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.db.database import Base
from app.core.encryption import EncryptedString

# How a candidate was produced. The distinction decides what may happen next.
METHOD_DETERMINISTIC = "deterministic"
METHOD_PROBABILISTIC = "probabilistic"

# A candidate's life. `auto_linked` is reachable ONLY from a deterministic
# identifier match; every probabilistic candidate must pass through a person.
CANDIDATE_PENDING = "pending_review"
CANDIDATE_MERGED = "merged"
CANDIDATE_REJECTED = "rejected"
CANDIDATE_AUTO_LINKED = "auto_linked"


class PatientIdentifier(Base):
    """An authority-assigned identifier for a patient.

    `value_hash` is what matching uses; `encrypted_value` exists so a clinician
    can be shown what was matched when reviewing. The pair is deliberate — the
    index searches on the hash and never needs to decrypt to find a duplicate.
    """

    __tablename__ = "patient_identifiers"
    __table_args__ = (
        UniqueConstraint(
            "system",
            "assigning_authority",
            "value_hash",
            "patient_id",
            name="uq_patient_identifier_value",
        ),
        Index("ix_patient_identifier_lookup", "system", "value_hash"),
    )

    id = Column(Integer, primary_key=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # national_id | mrn | passport | external_code
    system = Column(String(40), nullable=False, index=True)
    # Which organisation issued it. An MRN is only unique WITHIN an authority,
    # so matching without it would merge two people who share a number at
    # different hospitals.
    assigning_authority = Column(String(160), nullable=True)

    value_hash = Column(String(64), nullable=False, index=True)
    encrypted_value = Column(EncryptedString(512), nullable=True)

    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PatientMatchCandidate(Base):
    """A SUGGESTION that two patient records are the same person.

    Never an action. `status` begins at pending_review for anything
    probabilistic, and the reviewer's identity and reason are recorded when it
    moves.
    """

    __tablename__ = "patient_match_candidates"
    __table_args__ = (
        UniqueConstraint("patient_a_id", "patient_b_id", name="uq_patient_match_pair"),
        Index("ix_patient_match_status", "status"),
    )

    id = Column(Integer, primary_key=True)
    # Ordered so (a, b) and (b, a) cannot both exist: a_id is always the lower.
    patient_a_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    patient_b_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )

    method = Column(String(20), nullable=False)
    score = Column(Numeric(5, 4), nullable=False)
    # Exactly which attributes agreed, so a reviewer can see the basis rather
    # than a bare number. A score with no explanation is not reviewable.
    matched_on = Column(JSON, nullable=False)
    conflicts = Column(JSON, nullable=True)

    status = Column(String(24), nullable=False, default=CANDIDATE_PENDING, index=True)
    reviewed_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    decision_reason = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PatientMergeLog(Base):
    """An executed merge, recorded so it can be audited and reversed.

    v7 requires merge/unmerge and audit. `restore_payload` holds what is needed
    to put the merged record back — an incorrect merge of two people must be
    undoable without going to backups.
    """

    __tablename__ = "patient_merge_log"

    id = Column(Integer, primary_key=True)
    surviving_patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    merged_patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_id = Column(Integer, ForeignKey("patient_match_candidates.id"), nullable=True)

    merged_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    merged_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    reason = Column(Text, nullable=False)
    restore_payload = Column(JSON, nullable=True)

    unmerged_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    unmerged_at = Column(DateTime(timezone=True), nullable=True)
    unmerge_reason = Column(Text, nullable=True)


class PatientAlias(Base):
    """A name this patient has also been known by.

    Kept because a person who changes name must stay findable under the old one,
    and because a match on an alias is legitimate evidence a reviewer should see.
    """

    __tablename__ = "patient_aliases"
    __table_args__ = (UniqueConstraint("patient_id", "name_hash", name="uq_patient_alias_name"),)

    id = Column(Integer, primary_key=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name_hash = Column(String(64), nullable=False, index=True)
    encrypted_name = Column(EncryptedString(512), nullable=True)
    source = Column(String(60), nullable=True)  # merge | import | correction
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
