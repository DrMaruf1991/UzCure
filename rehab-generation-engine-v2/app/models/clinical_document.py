"""Traceable clinical source documents used by rehabilitation generation."""

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.core.encryption import EncryptedString, EncryptedText
from app.db.database import Base


class ClinicalDocument(Base):
    __tablename__ = "clinical_documents"
    __table_args__ = (
        UniqueConstraint(
            "patient_id",
            "sha256",
            name="uq_clinical_documents_patient_sha256",
        ),
    )

    id = Column(Integer, primary_key=True)
    patient_id = Column(
        Integer,
        ForeignKey("patients.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    clinic_id = Column(
        Integer,
        ForeignKey("clinics.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    uploaded_by_user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    document_kind = Column(String(30), nullable=False, default="other")
    original_filename = Column(EncryptedString(2048), nullable=False)
    content_type = Column(String(255), nullable=False)
    file_size_bytes = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False)
    extraction_method = Column(String(40), nullable=False)
    extracted_text = Column(EncryptedText, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
