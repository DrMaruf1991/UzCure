"""Governed cross-hospital exchange — v7 sections 18 and 76.

    "Do not implement unrestricted cross-hospital database access. Build
     GOVERNED interoperability with canonical patient identity and safe
     matching, organization/tenant identity, clinician identity and role, care
     relationship, applicable consent/legal basis, MINIMUM-NECESSARY
     disclosure, provenance, reconciliation ... conflict handling, access
     audit."

    "participating organizations must have EXPLICIT trust/integration
     relationships"                                                    — §76

    "cross-hospital access is minimum-necessary, RBAC/ABAC governed,
     consent/legal-basis aware and audited"                            — §76

WHAT WAS ALREADY HERE, AND WHAT WAS NOT

`cross_clinic_access` already grants one viewing clinic read access to one
patient's record at one origin clinic, revocably and attributably, and
`cross_clinic_read.origin_clinic_read()` is the RLS-safe primitive that performs
such a read. That is the care-relationship link in v7's chain.

Three links were missing, and each is a different question:

    TRUST        may these two organisations exchange at all? A per-patient
                 grant presupposes an answer nobody was recording. Without it,
                 any clinic that obtains a grant can read from any other, and
                 "participating organizations" means nothing.

    LEGAL BASIS  under what authority is THIS disclosure made? Consent is one
                 basis; vital interest and legal obligation are others, and
                 break-glass is a fourth that must never be silently
                 indistinguishable from the first three.

    SCOPE        which categories of record? v7 says minimum-necessary, which
                 is unenforceable unless the grant names what it covers.

WHY TRUST IS DIRECTED

`disclosing` and `receiving` are separate columns rather than an unordered
pair. Hospital A agreeing to disclose to B is not B agreeing to disclose to A;
modelling it as mutual would grant a direction nobody agreed to. Two rows
express a reciprocal arrangement, and that verbosity is the point.

WHY NONE OF THESE ARE UNDER ROW-LEVEL SECURITY

Two of them carry `patient_id`, which usually means the patient-scoped policy:
resolve the clinic through the patients row and filter on it. That is exactly
wrong here. The patient belongs to the DISCLOSING organisation, so such a policy
would hide every grant and every access record from the RECEIVING one -- the
party the grant exists to authorise, and the party whose reads the log exists to
record.

Nor is there a single `clinic_id` to filter on: every row names two
organisations, because a relationship between two parties is what it IS. The
same shape as cross_clinic_access and care_transition_packets, for the same
reason.

Authorisation therefore lives in the service layer, in `assert_may_disclose`,
which fails closed on trust, grant, scope and legal basis independently.

WHY BREAK-GLASS IS A LEGAL BASIS AND NOT A BYPASS

v7 permits emergency access "only when legally and operationally supported and
is strongly audited". Making it a *value* of legal_basis rather than a flag
that skips the checks means it travels through the same code path, lands in the
same audit log, and cannot be mistaken later for ordinary consented access.
"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.sql import func

from app.db.database import Base

# What may be exchanged. Categories rather than tables, because
# minimum-necessary is a clinical judgement about kinds of information, not a
# schema detail — and a receiving clinician asks for "medications", not for
# rows.
SCOPE_DIAGNOSES = "diagnoses"
SCOPE_MEDICATIONS = "medications"
SCOPE_ALLERGIES = "allergies"
SCOPE_LABS = "labs"
SCOPE_IMAGING = "imaging"
SCOPE_PROCEDURES = "procedures"
SCOPE_REHAB_PLAN = "rehab_plan"
SCOPE_OUTCOMES = "outcomes"
SCOPE_DOCUMENTS = "documents"

EXCHANGE_SCOPES: frozenset[str] = frozenset(
    {
        SCOPE_DIAGNOSES,
        SCOPE_MEDICATIONS,
        SCOPE_ALLERGIES,
        SCOPE_LABS,
        SCOPE_IMAGING,
        SCOPE_PROCEDURES,
        SCOPE_REHAB_PLAN,
        SCOPE_OUTCOMES,
        SCOPE_DOCUMENTS,
    }
)

TRUST_PENDING = "pending"
TRUST_ACTIVE = "active"
TRUST_SUSPENDED = "suspended"
TRUST_REVOKED = "revoked"

# The four bases a disclosure can rest on. Break-glass is one of them, not an
# escape from them.
BASIS_CONSENT = "consent"
BASIS_VITAL_INTEREST = "vital_interest"
BASIS_LEGAL_OBLIGATION = "legal_obligation"
BASIS_BREAK_GLASS = "break_glass"

LEGAL_BASES: frozenset[str] = frozenset(
    {BASIS_CONSENT, BASIS_VITAL_INTEREST, BASIS_LEGAL_OBLIGATION, BASIS_BREAK_GLASS}
)

DISCLOSURE_PENDING = "pending"
DISCLOSURE_GRANTED = "granted"
DISCLOSURE_DENIED = "denied"
DISCLOSURE_REVOKED = "revoked"
DISCLOSURE_EXPIRED = "expired"


class OrganizationTrust(Base):
    """An explicit, directed agreement that one organisation may disclose to another."""

    __tablename__ = "organization_trust"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'active', 'suspended', 'revoked')",
            name="ck_org_trust_status",
        ),
        CheckConstraint(
            "disclosing_clinic_id <> receiving_clinic_id",
            name="ck_org_trust_distinct",
        ),
        Index(
            "ix_org_trust_pair",
            "disclosing_clinic_id",
            "receiving_clinic_id",
            "status",
        ),
    )

    id = Column(Integer, primary_key=True)
    disclosing_clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )
    receiving_clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )

    status = Column(String(20), nullable=False, default=TRUST_PENDING, index=True)
    # The ceiling on what any disclosure under this relationship may cover. A
    # grant can be narrower; it can never be wider.
    permitted_scopes = Column(JSON, nullable=False, default=list)

    effective_from = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    effective_to = Column(DateTime(timezone=True), nullable=True)

    established_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    agreement_reference = Column(String(200), nullable=True)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DisclosureGrant(Base):
    """Authority to disclose one patient's record, in named categories, for a purpose.

    Narrower than the trust relationship above it in every dimension: one
    patient, a subset of the permitted scopes, and an expiry. That narrowing is
    what "minimum-necessary" means operationally — a relationship says two
    organisations may exchange, this says exactly what was released about whom
    and why.
    """

    __tablename__ = "disclosure_grants"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'granted', 'denied', 'revoked', 'expired')",
            name="ck_disclosure_status",
        ),
        CheckConstraint(
            "legal_basis IN ('consent', 'vital_interest', 'legal_obligation', 'break_glass')",
            name="ck_disclosure_legal_basis",
        ),
        Index("ix_disclosure_lookup", "patient_id", "receiving_clinic_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    disclosing_clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )
    receiving_clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )
    requesting_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    legal_basis = Column(String(30), nullable=False, index=True)
    # Points at the patient's consent when the basis is consent. Required in
    # that case and meaningless otherwise; the service enforces the pairing,
    # because a consent-based disclosure with no consent on file is the one
    # combination that must never exist.
    consent_record_id = Column(Integer, nullable=True)

    requested_scopes = Column(JSON, nullable=False, default=list)
    granted_scopes = Column(JSON, nullable=False, default=list)

    purpose = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, default=DISCLOSURE_PENDING, index=True)

    # Break-glass carries its own justification, separately from `purpose`, so
    # a reviewer can find every emergency access and read what was claimed at
    # the time.
    break_glass_justification = Column(Text, nullable=True)

    expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    decided_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    decision_reason = Column(Text, nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)


class DisclosureAccessLog(Base):
    """One recorded read of another organisation's record.

    Separate from the grant because a grant is authority and this is use, and
    the interesting audit questions are about use: what was actually looked at,
    by whom, how often, and under which basis. A grant that was never exercised
    and one exercised two hundred times look identical without this.
    """

    __tablename__ = "disclosure_access_log"
    __table_args__ = (Index("ix_disclosure_access_grant_at", "grant_id", "accessed_at"),)

    id = Column(Integer, primary_key=True)
    grant_id = Column(
        Integer, ForeignKey("disclosure_grants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    accessed_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    receiving_clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False, index=True)
    scope = Column(String(40), nullable=False, index=True)
    legal_basis = Column(String(30), nullable=False)
    record_count = Column(Integer, nullable=True)
    accessed_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
