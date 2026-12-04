"""QuarantinedUpload model — audit trail for rejected uploads.

P1-005 remediation (2026-05-11). Companion to app/core/malware_scan.py.

Every upload that fails malware scanning is recorded here BEFORE the
upload pipeline returns to the caller. The file bytes themselves are
NOT stored — only metadata, the SHA-256 digest, and the scan verdict.

Use cases:
  - Incident response: "show me every upload by user X that failed scan"
  - Forensics: "did anyone try to upload this hash before?"
  - Compliance: HIPAA audit trail requirement for security events

Retention: indefinite by policy. Add a cron task to purge entries older
than your retention window if regulatory scope requires it.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import relationship

from app.db.database import Base


class QuarantinedUpload(Base):
    """An upload attempt that failed signature or malware validation."""

    __tablename__ = "quarantined_uploads"

    id = Column(Integer, primary_key=True)
    uploaded_by_user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="User who attempted the upload. NULL if user was deleted.",
    )
    clinic_id = Column(
        Integer,
        ForeignKey("clinics.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    filename = Column(String(512), nullable=False)
    declared_content_type = Column(String(120), nullable=True)
    actual_content_type = Column(
        String(120),
        nullable=True,
        comment="libmagic-detected MIME (for signature-mismatch quarantines)",
    )
    scan_verdict = Column(
        String(40),
        nullable=False,
        index=True,
        comment=(
            "Why this upload was rejected. One of: "
            "'signature_mismatch', 'empty_file', "
            "'infected_hash', 'infected_clamav', "
            "'scan_unreachable', 'scan_failed'."
        ),
    )
    scan_signature = Column(
        String(255),
        nullable=True,
        comment="ClamAV signature name or matched hash hex. NULL for non-infection verdicts.",
    )
    file_size_bytes = Column(BigInteger, nullable=False, default=0)
    sha256 = Column(
        String(64),
        nullable=False,
        index=True,
        comment="Hex SHA-256 of the rejected file. Searchable for hash blacklist seeding.",
    )
    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    uploaded_by = relationship("User", foreign_keys=[uploaded_by_user_id])
    clinic = relationship("Clinic", foreign_keys=[clinic_id])

    def __repr__(self) -> str:
        return (
            f"<QuarantinedUpload id={self.id} verdict={self.scan_verdict} "
            f"filename={self.filename!r} sha256={self.sha256[:12]}...>"
        )
