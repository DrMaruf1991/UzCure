from sqlalchemy import Column, Integer, String, Text, DateTime, func
from app.db.database import Base


class RetractionWatch(Base):
    __tablename__ = "retraction_watch"
    id = Column(Integer, primary_key=True, index=True)
    pmid = Column(String(50), index=True, nullable=True)
    doi = Column(String(200), index=True, nullable=True)
    title = Column(Text, nullable=True)
    status = Column(
        String(50), nullable=False
    )  # "retracted", "expression_of_concern", "correction"
    reason = Column(Text, nullable=True)
    retraction_date = Column(DateTime(timezone=True), nullable=True)
    correction_doi = Column(String(200), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
