"""
InviteToken Model - Patient invite tokens for doctor-patient linking.
Includes atomic operations to prevent race conditions.
"""

from datetime import datetime, timedelta, timezone
from typing import Optional
from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    ForeignKey,
    Enum as SQLEnum,
    CheckConstraint,
)
from sqlalchemy.orm import relationship, Session
import enum
import secrets
from app.db.database import Base
from app.core.encryption import EncryptedString, EncryptedText


class InviteStatus(str, enum.Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class InviteToken(Base):
    __tablename__ = "invite_tokens"
    __table_args__ = (
        # A consumed invite (used_at set) MUST be in the ACCEPTED state. Both
        # mark_used() and atomic_claim() set status=ACCEPTED, used_at and
        # patient_id together — but is_valid()/atomic_claim gate a claim on
        # status alone. Without this, a row with used_at set yet status back at
        # PENDING would pass is_valid() and be re-claimed, linking a SECOND
        # patient account to one invite. The DB now makes that row impossible.
        # (The reverse, ACCEPTED => used_at, is intentionally NOT enforced: a
        # legacy accepted row with a linked patient has no honest timestamp to
        # backfill and cannot be un-accepted — mirrors v1045's no-fabrication ethic.)
        CheckConstraint(
            "used_at IS NULL OR status = 'ACCEPTED'",
            name="ck_invite_tokens_used_implies_accepted",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=True, index=True)
    token = Column(String(64), unique=True, index=True, nullable=False)
    doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    patient_name = Column(EncryptedString(512), nullable=False)
    patient_phone = Column(EncryptedString(512), nullable=True)
    diagnosis_hint = Column(EncryptedText, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    status = Column(SQLEnum(InviteStatus, native_enum=False, length=20), default=InviteStatus.PENDING)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=True, index=True)

    # v0.5.1 plan link
    rehab_plan_id = Column(Integer, ForeignKey("rehab_plans.id"), nullable=True, index=True)

    # Relationships
    doctor = relationship("User", foreign_keys=[doctor_id])
    patient = relationship("Patient", foreign_keys=[patient_id])

    @classmethod
    def generate_token(cls) -> str:
        """Generate a secure random token."""
        return secrets.token_hex(32)

    @classmethod
    def create_invite(
        cls,
        doctor_id: int,
        patient_name: str,
        patient_phone: Optional[str] = None,
        diagnosis_hint: Optional[str] = None,
        expires_hours: int = 72,
        plan_id: Optional[int] = None,
    ) -> "InviteToken":
        """Create a new invite token."""
        return cls(
            token=cls.generate_token(),
            doctor_id=doctor_id,
            patient_name=patient_name,
            patient_phone=patient_phone,
            diagnosis_hint=diagnosis_hint,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=expires_hours),
            status=InviteStatus.PENDING,
            rehab_plan_id=plan_id,
        )

    def is_valid(self) -> bool:
        """Check if token is still valid for use."""
        if self.status != InviteStatus.PENDING:
            return False
        if datetime.now(timezone.utc) > self.expires_at:
            return False
        return True

    def mark_used(self, patient_id: int) -> None:
        """Mark token as used (non-atomic version for backward compatibility)."""
        self.status = InviteStatus.ACCEPTED
        self.used_at = datetime.now(timezone.utc)
        self.patient_id = patient_id

    @classmethod
    def atomic_claim(cls, db: Session, token: str, patient_id: int) -> Optional["InviteToken"]:
        """
        Atomically claim an invite token.
        Returns the invite if successfully claimed, None if already claimed or invalid.

        This prevents race conditions where two users try to claim the same invite.
        """
        from sqlalchemy import and_

        # Use UPDATE ... WHERE to atomically check and update
        result = db.execute(
            cls.__table__.update()
            .where(
                and_(
                    cls.token == token,
                    cls.status == InviteStatus.PENDING,
                    cls.expires_at > datetime.now(timezone.utc),
                )
            )
            .values(
                status=InviteStatus.ACCEPTED,
                used_at=datetime.now(timezone.utc),
                patient_id=patient_id,
            )
        )

        # Check if any row was updated
        if result.rowcount == 0:
            return None

        db.commit()

        # Fetch and return the updated invite
        return db.query(cls).filter(cls.token == token).first()

    def cancel(self) -> None:
        """Cancel the invite."""
        if self.status == InviteStatus.PENDING:
            self.status = InviteStatus.CANCELLED

    def is_expired(self) -> bool:
        """Check if token has expired."""
        return datetime.now(timezone.utc) > self.expires_at

    def time_remaining(self) -> Optional[timedelta]:
        """Get time remaining before expiration."""
        if self.is_expired():
            return None
        return self.expires_at - datetime.now(timezone.utc)

    def __repr__(self):
        return f"<InviteToken(id={self.id}, token={self.token[:8]}..., status={self.status})>"
