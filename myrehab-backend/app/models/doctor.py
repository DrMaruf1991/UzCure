"""Doctor model — persistent global doctor profile.

This table represents the doctor's professional identity on the platform,
independent of any one clinic. Employment at clinics is modeled through
`doctor_clinic_memberships`, while temporary rehab relationships live in
`doctor_patient`.
"""

from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import (
    ForeignKey,
    String,
    Integer,
    Text,
    Float,
    DateTime,
    Date,
    Boolean,
    JSON,
    Index,
    text,
)
from sqlalchemy.sql import func
from datetime import date, datetime
from app.db.database import Base


class Doctor(Base):
    __tablename__ = "doctors"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)

    # ===== PROFESSIONAL PROFILE =====
    specialty: Mapped[str] = mapped_column(String(100), default="unspecified")
    subspecialties: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    specialty_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="unconfirmed",
        server_default="unconfirmed",
        index=True,
    )
    specialty_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    specialty_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    public_slug: Mapped[str | None] = mapped_column(
        String(120), unique=True, nullable=True, index=True
    )
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    experience_years: Mapped[int | None] = mapped_column(Integer, nullable=True)
    portfolio_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    # ===== END PROFESSIONAL PROFILE =====

    # ===== VERIFICATION & VISIBILITY =====
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    is_public_profile: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    # What the verifier checked (v1116): the answer to "is this person the
    # doctor they claim to be?" after the fact.
    license_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    license_expires_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    verification_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # ===== END VERIFICATION & VISIBILITY =====

    # ===== RATINGS & REVIEWS =====
    review_count: Mapped[int] = mapped_column(Integer, default=0)
    rating_avg: Mapped[float | None] = mapped_column(Float, nullable=True)
    # ===== END RATINGS & REVIEWS =====

    # ===== ACTIVITY TRACKING =====
    last_clinical_activity_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # ===== END ACTIVITY TRACKING =====

    # ===== TIMESTAMPS =====
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    # ===== END TIMESTAMPS =====

    # Relationships
    reviews = relationship(
        "DoctorReview",
        primaryjoin="Doctor.user_id == foreign(DoctorReview.doctor_user_id)",
        foreign_keys="DoctorReview.doctor_user_id",
        order_by="desc(DoctorReview.reviewed_at)",
        lazy="selectin",
    )


class DoctorSpecialtyAudit(Base):
    """Append-only history for clinically significant profile classification changes."""

    __tablename__ = "doctor_specialty_audits"

    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(
        ForeignKey("doctors.id", ondelete="CASCADE"), nullable=False, index=True
    )
    changed_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    previous_specialty: Mapped[str | None] = mapped_column(String(100), nullable=True)
    previous_subspecialties: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    requested_specialty: Mapped[str] = mapped_column(String(100), nullable=False)
    requested_subspecialties: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    previous_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    resulting_status: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # A doctor's change REQUEST carries its own state (v1135). It was inferred from "the
    # newest audit row is pending_review", so any later audit — an automatic confirmation of
    # the doctor's previous choice — silently closed a request nobody reviewed.
    #   open        waiting for the system admin
    #   approved    the system admin approved it (the approval audit follows)
    #   rejected    the system admin rejected it
    #   superseded  a newer request from the doctor, or a system-admin assignment, replaced it
    # NULL on every row that is not a request.
    request_state: Mapped[str | None] = mapped_column(String(16), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    __table_args__ = (
        # At most one open request per doctor, enforced by the database.
        Index(
            "uq_doctor_specialty_audits_one_open_request",
            "doctor_id",
            unique=True,
            postgresql_where=text("request_state = 'open'"),
            sqlite_where=text("request_state = 'open'"),
        ),
        # The system admin's queue: open requests, oldest first.
        Index("ix_doctor_specialty_audits_request_state_created", "request_state", "created_at"),
    )
