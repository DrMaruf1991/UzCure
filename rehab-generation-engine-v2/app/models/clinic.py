from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text
from sqlalchemy.sql import func
from app.db.database import Base


class Clinic(Base):
    __tablename__ = "clinics"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    slug = Column(String(100), unique=True, nullable=False, index=True)
    address = Column(Text, nullable=True)
    city = Column(String(100), nullable=True)
    country = Column(String(100), default="UZ", nullable=False)
    phone = Column(String(50), nullable=True)
    email = Column(String(200), nullable=True)
    license_number = Column(String(100), nullable=True)
    max_patients = Column(Integer, default=500, nullable=False)
    max_doctors = Column(Integer, default=50, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    plan_tier = Column(
        String(50), default="standard", nullable=False
    )  # free | standard | premium | enterprise
    website = Column(String(200), nullable=True)
    founded_year = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<Clinic(id={self.id}, slug={self.slug})>"
