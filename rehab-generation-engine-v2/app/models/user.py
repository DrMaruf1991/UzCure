from datetime import datetime, timezone
from sqlalchemy import Boolean, DateTime, String, event
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.database import Base
from app.core.encryption import EncryptedString, hash_field


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)

    # HIPAA-compliant PHI encryption (v827 migration)
    encrypted_phone: Mapped[str | None] = mapped_column(EncryptedString(512), nullable=True)
    phone_hash: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    encrypted_full_name: Mapped[str | None] = mapped_column(EncryptedString(512), nullable=True)
    full_name_hash: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)

    hashed_password: Mapped[str | None] = mapped_column(String(255), nullable=True)

    phone_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    role: Mapped[str] = mapped_column(String(20), default="patient", index=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Chrome + notification language. Frontend PATCHes this when the user
    # changes locale so push notifications match in-app language. NULL →
    # caller falls back to 'uz' (all clinics Uzbek today).
    preferred_language: Mapped[str | None] = mapped_column(String(8), nullable=True)

    # IANA zone driving quiet hours, digest slots and reminder scheduling
    # (v1096, spec §7/§22.12). Was a module-level Asia/Tashkent constant in
    # notification_router; every existing user is backfilled to that same zone
    # so making it data changed no one's schedule. NULL → caller falls back to
    # the clinic default, so a row created outside this migration still works.
    timezone_name: Mapped[str | None] = mapped_column(String(64), nullable=True)

    refresh_token_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    refresh_token_jti: Mapped[str | None] = mapped_column(String(255), nullable=True)
    refresh_token_expires_at: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Administrator-issued first-login credential (v1115). While set, every
    # endpoint outside /api/auth/ answers 403 PASSWORD_CHANGE_REQUIRED.
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    temp_password_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    # Doctor profile now lives in `doctors` table (see v801 migration).
    doctor_profile = relationship(
        "Doctor",
        primaryjoin="User.id == Doctor.user_id",
        foreign_keys="Doctor.user_id",
        uselist=False,
        viewonly=True,
    )

    # Support conversations
    support_conversations = relationship(
        "SupportConversation", back_populates="user", cascade="all, delete-orphan"
    )

    @property
    def phone(self) -> str | None:
        """Get decrypted phone number."""
        return self.encrypted_phone

    @phone.setter
    def phone(self, value: str | None) -> None:
        """Set phone and auto-generate hash."""
        self.encrypted_phone = value
        if value:
            self.phone_hash = hash_field(value)
        else:
            self.phone_hash = None

    @property
    def full_name(self) -> str | None:
        """Get decrypted full name."""
        return self.encrypted_full_name

    @full_name.setter
    def full_name(self, value: str | None) -> None:
        """Set full name."""
        self.encrypted_full_name = value

    @property
    def is_verified_doctor(self) -> bool:
        if self.role != "doctor":
            return False
        return bool(self.doctor_profile and self.doctor_profile.is_verified)

    @property
    def is_doctor(self) -> bool:
        return self.role == "doctor"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def is_patient(self) -> bool:
        return self.role == "patient"

    @property
    def is_clinic_admin(self) -> bool:
        return self.role == "clinic_admin"

    @property
    def is_caregiver(self) -> bool:
        return self.role == "caregiver"

    def __repr__(self) -> str:
        return f"<User(id={self.id}, role={self.role})>"


# Auto-populate phone_hash on insert/update
@event.listens_for(User, "before_insert")
@event.listens_for(User, "before_update")
def populate_user_hash_fields(mapper, connection, target):
    """Auto-generate hash fields for searchability of encrypted PHI."""
    if target.encrypted_phone is not None:
        target.phone_hash = hash_field(target.encrypted_phone)
    else:
        target.phone_hash = None
    if target.encrypted_full_name is not None:
        target.full_name_hash = hash_field(target.encrypted_full_name)
    else:
        target.full_name_hash = None
