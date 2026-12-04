"""
Valid Indications — v6.1 Table 9 (MED-RT ingest)
Drug-condition relationships from MED-RT: may_treat, contraindicated_with, may_prevent.
NOTE: MED-RT is US NLM data. Non-US drugs will have gaps — system falls back to ATC-class checks.
"""

from sqlalchemy import Column, Integer, String, Date, DateTime
from sqlalchemy.sql import func
from app.db.database import Base


class ValidIndication(Base):
    __tablename__ = "valid_indications"

    id = Column(Integer, primary_key=True, index=True)
    rxcui = Column(Integer, nullable=False, index=True)
    drug_name = Column(String(255), nullable=True)
    relationship = Column(
        String(30), nullable=False
    )  # may_treat, contraindicated_with, may_prevent
    condition_mesh_id = Column(String(20), nullable=True)
    condition_name = Column(String(255), nullable=False)
    condition_icd10_mapped = Column(String(10), nullable=True, index=True)
    source = Column(String(50), default="MED-RT")
    source_version = Column(Date, nullable=True)
    ingested_at = Column(DateTime(timezone=True), server_default=func.now())
