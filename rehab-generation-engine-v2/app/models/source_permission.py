"""Durable permission authority and immutable usage history.

The only provisioned rows are the owner's versioned decisions
(app/features/plan_generation/source_grants, applied by migration
v1210_owner_approved_sources). Those rows carry no user: a resource names its
manifest sha256, a revision has basis ``owner_decision`` and no reviewer, an
event is an ``owner_decision_*`` kind. Every other row keeps its actual user.
"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from app.core.encryption import EncryptedText
from app.db.database import Base


def scope_constraint(name):
    return CheckConstraint(
        "(scope_key = 'public' AND clinic_id IS NULL) OR "
        "(clinic_id IS NOT NULL AND clinic_id > 0 AND scope_key = 'clinic:' || CAST(clinic_id AS VARCHAR))",
        name=name,
    )


# Exactly mirrored by migration v1210_owner_approved_sources.
OWNER_RESOURCE_CHECK = (
    "(created_by IS NOT NULL AND owner_manifest_sha256 IS NULL) OR "
    "(created_by IS NULL AND owner_manifest_sha256 IS NOT NULL AND length(owner_manifest_sha256) = 64)"
)
# reviewed_by may be NULL only for the owner's decision; recorded_by is NULL only
# when the migration recorded it (an admin revoking an owner grant is recorded).
OWNER_REVISION_CHECK = (
    "(COALESCE(authority_basis, '') = 'owner_decision' AND reviewed_by IS NULL) OR "
    "(COALESCE(authority_basis, '') <> 'owner_decision' AND reviewed_by IS NOT NULL AND recorded_by IS NOT NULL)"
)
OWNER_EVENT_KINDS = ("owner_decision_issued", "owner_decision_revoked")
OWNER_EVENT_CHECK = (
    "actor_id IS NOT NULL OR event_kind IN ('owner_decision_issued', 'owner_decision_revoked')"
)


class SourcePermissionResource(Base):
    __tablename__ = "source_permission_resources"
    id = Column(String(36), primary_key=True)
    scope_key = Column(String(40), nullable=False)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=True)
    source_id = Column(String(200), nullable=False)
    dataset_id = Column(String(200), nullable=False)
    resource_id = Column(String(500), nullable=True)
    resource_version = Column(String(200), nullable=True)
    source_uri_sha256 = Column(String(64), nullable=True)
    content_sha256 = Column(String(64), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)
    owner_manifest_sha256 = Column(String(64), nullable=True)
    __table_args__ = (
        scope_constraint("ck_permission_resource_scope"),
        CheckConstraint(OWNER_RESOURCE_CHECK, name="ck_permission_resource_creator"),
        Index("ix_permission_resource_source", "source_id", "dataset_id"),
    )


class SourcePermissionGrant(Base):
    __tablename__ = "source_permission_grants"
    id = Column(String(36), primary_key=True)
    resource_id = Column(String(36), ForeignKey("source_permission_resources.id"), nullable=False)
    scope_key = Column(String(40), nullable=False)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=True)
    current_revision = Column(Integer, nullable=False)
    __table_args__ = (
        scope_constraint("ck_permission_grant_scope"),
        CheckConstraint("current_revision >= 1", name="ck_permission_current_revision"),
        ForeignKeyConstraint(
            ["id", "current_revision"],
            ["source_permission_revisions.grant_id", "source_permission_revisions.revision"],
            name="fk_permission_current_revision",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
        UniqueConstraint("id", "scope_key", name="uq_permission_grant_scope"),
    )


class SourcePermissionRevision(Base):
    __tablename__ = "source_permission_revisions"
    grant_id = Column(String(36), primary_key=True)
    revision = Column(Integer, primary_key=True)
    scope_key = Column(String(40), nullable=False)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=True)
    snapshot = Column(JSON, nullable=False)  # No evidence reference or reviewer in public JSON.
    authority_basis = Column(String(30), nullable=True)
    evidence_reference = Column(EncryptedText, nullable=True)
    evidence_sha256 = Column(String(64), nullable=True)
    reviewed_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    recorded_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        scope_constraint("ck_permission_revision_scope"),
        CheckConstraint(OWNER_REVISION_CHECK, name="ck_permission_revision_reviewer"),
        ForeignKeyConstraint(
            ["grant_id", "scope_key"],
            ["source_permission_grants.id", "source_permission_grants.scope_key"],
        ),
        CheckConstraint("revision >= 1", name="ck_permission_revision_positive"),
    )


class SourcePermissionEvent(Base):
    __tablename__ = "source_permission_events"
    id = Column(String(36), primary_key=True)
    grant_id = Column(String(36), nullable=False)
    revision = Column(Integer, nullable=False)
    scope_key = Column(String(40), nullable=False)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=True)
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    recorded_at = Column(DateTime(timezone=True), nullable=False)
    event_kind = Column(String(30), nullable=False)
    reason_reference = Column(EncryptedText, nullable=False)
    __table_args__ = (
        scope_constraint("ck_permission_event_scope"),
        CheckConstraint(OWNER_EVENT_CHECK, name="ck_permission_event_actor"),
        ForeignKeyConstraint(
            ["grant_id", "revision"],
            ["source_permission_revisions.grant_id", "source_permission_revisions.revision"],
        ),
        ForeignKeyConstraint(
            ["grant_id", "scope_key"],
            ["source_permission_grants.id", "source_permission_grants.scope_key"],
        ),
        UniqueConstraint("grant_id", "revision", name="uq_permission_revision_event"),
    )


class SourcePermissionUsage(Base):
    __tablename__ = "source_permission_usage"
    id = Column(String(36), primary_key=True)
    scope_key = Column(String(40), nullable=False)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False)
    # A real admitted case can precede patient enrollment. Its immutable
    # clinic/job/revision and authenticated consumer remain mandatory.
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=True)
    job_id = Column(String(36), ForeignKey("plan_generation_jobs.id"), nullable=False)
    plan_revision = Column(Integer, nullable=False)
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    worker_id = Column(String(64), nullable=True)
    worker_attempt = Column(Integer, nullable=True)
    operation_key = Column(String(100), nullable=False)
    request_snapshot = Column(EncryptedText, nullable=False)
    decision_fingerprint = Column(String(64), nullable=False)
    recorded_at = Column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        scope_constraint("ck_permission_usage_scope"),
        UniqueConstraint("id", "scope_key", "job_id", name="uq_permission_usage_scope"),
        UniqueConstraint("job_id", "operation_key", name="uq_permission_usage_operation"),
        CheckConstraint("plan_revision >= 0", name="ck_permission_usage_revision"),
        CheckConstraint(
            "(actor_id IS NOT NULL AND worker_id IS NULL AND worker_attempt IS NULL) OR "
            "(actor_id IS NULL AND worker_id IS NOT NULL AND worker_attempt > 0)",
            name="ck_permission_usage_actor",
        ),
    )


class SourcePermissionDependency(Base):
    __tablename__ = "source_permission_dependencies"
    usage_id = Column(String(36), primary_key=True)
    grant_id = Column(String(36), primary_key=True)
    grant_revision = Column(Integer, nullable=False)
    scope_key = Column(String(40), nullable=False)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False)
    job_id = Column(String(36), ForeignKey("plan_generation_jobs.id"), nullable=False)
    __table_args__ = (
        scope_constraint("ck_permission_dependency_scope"),
        ForeignKeyConstraint(
            ["usage_id", "scope_key", "job_id"],
            [
                "source_permission_usage.id",
                "source_permission_usage.scope_key",
                "source_permission_usage.job_id",
            ],
        ),
        ForeignKeyConstraint(
            ["grant_id", "grant_revision"],
            ["source_permission_revisions.grant_id", "source_permission_revisions.revision"],
        ),
        Index("ix_permission_dependency_job", "job_id", "grant_id"),
    )
