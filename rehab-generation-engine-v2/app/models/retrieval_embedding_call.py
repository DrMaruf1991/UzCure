"""One row per physical embedding request, written BEFORE the request.

The embedding twin of `plan_generation_calls` (G0 write-ahead ledger). It is a
separate table on purpose: an embedding request is paid and must be visible,
but it is not one of the three logical generation calls and must never take
one of a job's physical request slots, which `plan_generation_calls` counts.

No text is stored: the inputs of a query embedding are derived from a case, so
the row keeps only their count, their character total and a SHA-256 of the
batch. Tokens, cost, latency, model and the provider's request id are recorded
as the provider reported them.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, Numeric, String, text
from sqlalchemy.sql import func

from app.db.database import Base
from app.core import runtime_identity as _runtime_identity


class RetrievalEmbeddingCall(Base):
    __tablename__ = "retrieval_embedding_calls"
    __table_args__ = (
        Index("ix_retrieval_embedding_calls_ledger_key", "ledger_key"),
        Index("ix_retrieval_embedding_calls_job_id", "job_id"),
        Index("uq_retrieval_embedding_calls_reservation", "reservation_token", unique=True),
    )

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    reservation_token = Column(String(32), nullable=False)
    # A job id for query embeddings, `eval:<run>` inside an evaluation run,
    # `embed:<run>` for an offline registry refresh.
    ledger_key = Column(String(40), nullable=False)
    job_id = Column(String(36), nullable=True)
    purpose = Column(String(24), nullable=False)
    request_index = Column(Integer, nullable=False, default=0)
    provider = Column(String(20), nullable=True)
    model = Column(String(80), nullable=False)
    input_count = Column(Integer, nullable=False)
    input_chars = Column(Integer, nullable=False)
    inputs_sha256 = Column(String(64), nullable=False)
    outcome = Column(String(16), nullable=False, default="pending", server_default=text("'pending'"))
    input_tokens = Column(Integer, nullable=True)
    estimated_cost_usd = Column(Numeric(10, 6), nullable=True)
    latency_ms = Column(Integer, nullable=True)
    dims = Column(Integer, nullable=True)
    error_class = Column(String(80), nullable=True)
    provider_request_id = Column(String(120), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    ended_at = Column(DateTime(timezone=True), nullable=True)
    # D8: the build that wrote this row (app.core.runtime_identity, the one
    # source). NULL means the runtime was not given that identity.
    engine_commit = Column(String(40), nullable=True, default=lambda: _runtime_identity.engine_commit())
    image_id = Column(String(71), nullable=True, default=lambda: _runtime_identity.image_id())
