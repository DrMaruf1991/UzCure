"""Shared, cross-instance rate-limit counters.

One row per rate-limit key. Exists so both rate limiters can count in a place
every app instance can see: in-memory counters live in a single worker process,
so with N instances the effective limit is N x the configured one — "5 login
attempts per minute" becomes 5N, and brute-force protection weakens in
proportion to how many instances are running.

Written by `app.core.rate_limit_pg`, never by request handlers. Every update is
a single `INSERT ... ON CONFLICT DO UPDATE ... RETURNING` so concurrent hits
serialise on the row and no increment is lost.

Deliberately NOT tenant-scoped — no `clinic_id`. A key is an IP or `user:<id>`,
and the control must work for unauthenticated traffic (login, OTP) before any
clinic is known. Adding `clinic_id` would also pull an infrastructure table into
the RLS tenant-isolation gate, where it does not belong.

Contains no PHI. Rows are short-lived and purged once their window passes.
"""

from sqlalchemy import BigInteger, Column, DateTime, Index, Text

from app.db.database import Base


class RateLimitCounter(Base):
    __tablename__ = "rate_limit_counters"

    # The full `limits` key, e.g. "LIMITER/1.2.3.4/5/1/minute". Text, not a
    # bounded VARCHAR: a truncating column would let two distinct limits collide
    # on one counter — the same failure mode as the VARCHAR(5) that turned
    # "uz-cyrl" into "uz-cy".
    key = Column(Text, primary_key=True, nullable=False)
    count = Column(BigInteger, nullable=False, server_default="0")
    # When this window ends. Compared against the SERVER clock (`now()`), so all
    # instances agree regardless of per-host clock skew.
    expires_at = Column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_rate_limit_counters_expires_at", "expires_at"),)
