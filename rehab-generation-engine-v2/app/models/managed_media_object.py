"""Immutable native storage identity; registration requires repository admission.

Public source scope is not public read access. No patient/job snapshot, grant,
clinical approval, raw source URL or protected legal evidence is stored here.
The integrating repository must validate actual actor/worker and current rights.
"""

from datetime import datetime, timezone
import re
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Integer, JSON, String

from app.core.managed_media_storage import CHUNK_BYTES, NativeMediaDescriptor
from app.db.database import Base

_SHA = re.compile(r"[0-9a-f]{64}\Z")


class ManagedMediaObject(Base):
    __tablename__ = "managed_media_objects"

    id = Column(String(36), primary_key=True)
    scope_key = Column(String(40), nullable=False)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=True)
    permission_resource_id = Column(String(36), ForeignKey("source_permission_resources.id"), nullable=False)
    resource_version = Column(String(200), nullable=False)
    source_uri_sha256 = Column(String(64), nullable=False)
    content_sha256 = Column(String(64), nullable=False)
    content_size = Column(BigInteger, nullable=False)
    content_type = Column(String(40), nullable=False)
    storage_key = Column(String(160), nullable=False, unique=True)
    chunk_bytes = Column(Integer, nullable=False)
    chunk_sha256 = Column(JSON, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    worker_id = Column(String(64), nullable=True)
    worker_attempt = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False)
    __table_args__ = (
        CheckConstraint("(scope_key='public' AND clinic_id IS NULL) OR "
                        "(clinic_id IS NOT NULL AND clinic_id>0 AND scope_key='clinic:' || CAST(clinic_id AS VARCHAR))",
                        name="ck_managed_media_scope"),
        CheckConstraint("content_size>0 AND chunk_bytes=1048576", name="ck_managed_media_size"),
        CheckConstraint("content_type IN ('video/mp4','video/webm')", name="ck_managed_media_type"),
        CheckConstraint("(created_by IS NOT NULL AND worker_id IS NULL AND worker_attempt IS NULL) OR "
                        "(created_by IS NULL AND worker_id IS NOT NULL AND worker_attempt IS NOT NULL "
                        "AND worker_attempt>0 AND length(trim(worker_id))>0)",
                        name="ck_managed_media_actor"),
    )

    @classmethod
    def from_descriptor(cls, descriptor, resource, *, created_by=None, worker_id=None, worker_attempt=None):
        """Pure metadata conversion after repository admission, never a grant.

        An unbound resource content hash is permitted only because the caller
        must evaluate explicit byte-bound resource grants. This converter does
        not substitute for that evaluator, authenticated actor or worker fence.
        """
        if not isinstance(descriptor, NativeMediaDescriptor):
            raise ValueError("Server native descriptor required")
        descriptor.validate()
        try:
            UUID(resource.id)
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("Persisted permission resource required") from exc
        expected_scope = "public" if resource.clinic_id is None else f"clinic:{resource.clinic_id}"
        if (resource.scope_key != expected_scope
                or (resource.clinic_id is not None and (type(resource.clinic_id) is not int or resource.clinic_id <= 0))
                or not isinstance(resource.resource_version, str) or not resource.resource_version.strip()
                or not isinstance(resource.source_uri_sha256, str) or not _SHA.fullmatch(resource.source_uri_sha256)
                or resource.content_sha256 not in (None, descriptor.content_sha256)):
            raise ValueError("Native object and permission resource identity differ")
        clinician = type(created_by) is int and created_by > 0 and worker_id is None and worker_attempt is None
        worker = (created_by is None and isinstance(worker_id, str) and bool(worker_id.strip())
                  and type(worker_attempt) is int and worker_attempt > 0)
        if not (clinician or worker):
            raise ValueError("Exactly one server actor or worker claim is required")
        return cls(
            id=descriptor.object_id, scope_key=resource.scope_key, clinic_id=resource.clinic_id,
            permission_resource_id=resource.id, resource_version=resource.resource_version,
            source_uri_sha256=resource.source_uri_sha256, content_sha256=descriptor.content_sha256,
            content_size=descriptor.content_size, content_type=descriptor.content_type,
            storage_key=descriptor.storage_key, chunk_bytes=CHUNK_BYTES,
            chunk_sha256=list(descriptor.chunk_sha256), created_by=created_by,
            worker_id=worker_id, worker_attempt=worker_attempt, created_at=datetime.now(timezone.utc),
        )

    def to_descriptor(self):
        result = NativeMediaDescriptor(self.id, self.storage_key, self.content_sha256, self.content_size,
                                       self.content_type, self.chunk_bytes, tuple(self.chunk_sha256))
        result.validate()
        return result
