"""
Country Formulary & Related Availability Tables (v4)
====================================================

Deterministic drug/device/intervention availability lookup.
The LLM NEVER judges local availability — these tables do.

Reference: UzCure_NewsDR.md §13 (v4 new tables)
"""

from sqlalchemy import Column, Integer, String, Text, DateTime, Date, Boolean, func
from sqlalchemy.dialects.postgresql import ARRAY
from app.db.database import Base


class CountryFormulary(Base):
    """Country-specific drug formulary. Curated, verified by UzCure team."""

    __tablename__ = "country_formulary"

    id = Column(Integer, primary_key=True, index=True)
    country = Column(String(5), nullable=False, index=True)  # ISO: "UZ", "RU", "KZ"
    generic_name = Column(String(200), nullable=False, index=True)
    atc_code = Column(String(10), nullable=True)
    brand_names = Column(ARRAY(String), nullable=True)  # local brand names
    status = Column(String(30), default="available")
    # "available" | "restricted" | "hospital_only" | "discontinued"
    reimbursed = Column(Boolean, default=False)
    regulatory_approval_date = Column(Date, nullable=True)
    source = Column(String(100), nullable=True)  # "UZ_MOH_formulary", "RU_VED", etc.
    last_verified = Column(Date, nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class WHOEssentialMedicine(Base):
    """WHO Essential Medicines List (synced from WHO)."""

    __tablename__ = "who_essential_medicines"

    id = Column(Integer, primary_key=True, index=True)
    generic_name = Column(String(200), nullable=False, index=True)
    atc_code = Column(String(10), nullable=True)
    category = Column(String(100), nullable=True)  # WHO therapeutic category
    section = Column(String(50), nullable=True)  # WHO EML section number
    is_complementary = Column(Boolean, default=False)
    who_eml_version = Column(String(20), nullable=True)  # e.g. "23rd (2023)"
    synced_at = Column(DateTime(timezone=True), server_default=func.now())


class DeviceAvailability(Base):
    """Device availability registry per country."""

    __tablename__ = "device_availability"

    id = Column(Integer, primary_key=True, index=True)
    country = Column(String(5), nullable=False, index=True)
    device_name = Column(String(300), nullable=False)
    device_category = Column(String(100), nullable=True)
    # "imaging" | "rehab_equipment" | "prosthetic" | etc.
    is_available = Column(Boolean, default=False)
    regulatory_status = Column(String(50), nullable=True)
    # "approved" | "not_registered" | "restricted"
    typical_setting = Column(String(50), nullable=True)
    # "tertiary_hospital" | "rehab_center" | "outpatient"
    last_verified = Column(Date, nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
