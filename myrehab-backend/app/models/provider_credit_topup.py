"""Provider credit top-up record. One row per LLM provider; admin overwrites the
amount after each Plans & Billing payment so the AI Metrics dashboard can compute
remaining balance = topped_up_usd − spent_usd (spent is summed live from
`llm_usage_log`).

This intentionally does NOT track every individual top-up event — `created_at`
and `updated_at` cover the audit timeline; if a per-event ledger is ever needed,
add a separate `provider_credit_topup_events` history table.
"""

from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, String

from app.db.database import Base


class ProviderCreditTopup(Base):
    __tablename__ = "provider_credit_topups"

    id = Column(Integer, primary_key=True, autoincrement=True)
    provider = Column(String(50), unique=True, nullable=False, index=True)
    amount_usd = Column(Float, nullable=False, default=0.0)
    note = Column(String(500), nullable=True)
    set_by_user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
