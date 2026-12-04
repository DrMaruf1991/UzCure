from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.sql import func
from app.db.database import Base


class ClinicDomain(Base):
    __tablename__ = "clinic_domains"

    id = Column(Integer, primary_key=True, index=True)
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )
    domain = Column(String(255), unique=True, nullable=False, index=True)
    is_primary = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    def __repr__(self) -> str:
        return f"<ClinicDomain(id={self.id}, domain={self.domain}, clinic_id={self.clinic_id})>"
