"""Cluster-wide counters for the doctor-assignment query guard.

`app/core/assignment_guard.py` classifies every executed statement that scopes
itself to a LIVE doctor-patient assignment by whether it also excludes ended
episodes. Those counts lived in per-process memory, and this app runs four
instances behind a load balancer, so a `/health` read reported only whichever
instance the balancer picked — measured 2026-07-27 as observed = 0, 2, 4, 2, 2, 2
for the same traffic. A detector that sees a quarter of the fleet can report
`ok: true` while another instance serves an unguarded query.

This table is the shared store. Instances buffer in memory and merge here from
their own `/health`, which Azure polls per instance — never from the SQLAlchemy
cursor event, since writing to the database inside the listener that observes
database writes would be re-entrant.

Deliberately NOT tenant-scoped: there is no `clinic_id`. This is infrastructure
telemetry about QUERY SHAPE, not clinical data, and adding `clinic_id` would
pull it into the RLS tenant-isolation gate where it does not belong — the same
reasoning recorded on `RateLimitCounter`.

Contains no PHI. `samples` holds WHERE-clause shapes whose string and numeric
literals are already scrubbed to `?` before publication, precisely so bound
patient and clinic identifiers cannot reach this table or `/health`.
"""

from sqlalchemy import JSON, BigInteger, Column, DateTime, Integer, text
from sqlalchemy.dialects.postgresql import JSONB

from app.db.database import Base


class AssignmentGuardStat(Base):
    __tablename__ = "assignment_guard_stats"

    # A single logical row. Constant id so concurrent instances contend on ONE
    # row via ON CONFLICT rather than accumulating a row per process — which
    # would reproduce the per-instance split this table exists to remove.
    id = Column(Integer, primary_key=True, autoincrement=False)

    observed = Column(BigInteger, nullable=False, server_default="0")
    guarded = Column(BigInteger, nullable=False, server_default="0")
    # MUST stay 0. Non-zero means a query constrained itself to an active
    # assignment without excluding ended episodes.
    unguarded = Column(BigInteger, nullable=False, server_default="0")

    # Capped, de-duplicated WHERE-clause shapes, so a non-zero count can be
    # located rather than merely alarming, and a persistent defect cannot grow
    # this row without bound.
    # JSONB on Postgres (the flush uses jsonb_agg / jsonb_array_elements_text);
    # generic JSON on sqlite so the model is still creatable in the test suite.
    # A bare `[]` default is not valid sqlite DDL — the literal must be quoted.
    samples = Column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        server_default=text("'[]'"),
    )

    # CURRENT_TIMESTAMP, not now(): both dialects accept it, and the model has
    # to build on sqlite for the tests. The migration keeps now() on Postgres.
    updated_at = Column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
