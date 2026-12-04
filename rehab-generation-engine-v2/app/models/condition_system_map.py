"""
Condition System Map — Maps diagnosis keywords to body_system values.
DB-first layer on top of hardcoded elif chain in claude_rehab_engine.
Admin can add new condition mappings without code deploys.
"""

from sqlalchemy import Column, Integer, String, Boolean, Numeric
from sqlalchemy.sql import func
from sqlalchemy import DateTime
from app.db.database import Base


class ConditionSystemMap(Base):
    __tablename__ = "condition_system_map"

    id = Column(Integer, primary_key=True, index=True)
    keyword = Column(String(255), nullable=False, index=True, unique=True)
    body_system = Column(String(50), nullable=False, index=True)
    priority = Column(Numeric(8, 4), default=1.0)  # Higher = matched first
    language = Column(String(35), default="en")  # en, ru, uz
    is_active = Column(Boolean, default=True)
    source = Column(String(50), default="seed")  # seed, admin, api
    created_at = Column(DateTime(timezone=True), server_default=func.now())
