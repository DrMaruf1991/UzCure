"""Persist the technical trace identity alongside the business generation id.

Revision ID: v1098_generation_trace_identity
Revises: v1097_escalation_and_financial

v1.1 §5 requires TWO identities to be kept side by side:

    generation_id = durable business identity
    trace_id      = distributed technical execution identity

and §16 step 2 of the root-cause protocol is literally "CAPTURE generation_id +
trace_id". The audit's correlation chain -- BUILD SHA -> CLINIC -> DOCTOR ->
PATIENT -> EPISODE -> REQUEST ID -> JOB ID -> WORKER/ATTEMPT -> MODEL CALLS ->
PLAN -> POSTGRES -> FRONTEND -> PATIENT CONSEQUENCE -- cannot be walked without
it.

MEASURED, production Application Insights, 2026-09-02:

  * the W3C trace context IS propagated: `inject_trace_context` stamps a
    `__trace_context` carrier into the job payload, and the worker opens
    `generation_span(job_id, ...)` from it, naming the span `rehab.generation`
    and setting the allowlisted attribute `uzcure.generation_id`;
  * and yet, over a 24-hour window across dependencies, requests, traces,
    customEvents and customMetrics, `name has 'rehab'` returns ZERO rows, and a
    real job id returns ZERO rows. Auto-instrumented SQL and HTTP spans arrive
    in their thousands, so the exporter itself is working.

So the technical identity exists in flight and lands nowhere queryable. The
attribute is on the allowlist and the sanitizer only strips attributes -- never
drops spans -- so neither is the cause; the exporter path was not isolated
further from a read-only position, and that is recorded as UNVERIFIED rather
than guessed at.

This migration does not chase the exporter. It applies v1.1 §2 instead --
"PostgreSQL is business truth" -- and puts the technical identity in the durable
record, where support can reach it with a query and where it survives whatever
any vendor SDK does or does not deliver. The trace context was already being
carried inside the encrypted `request_payload`; it simply was not addressable.

Nullable and additive: existing rows keep NULL, nothing reads it as required,
and the downgrade is exact.
"""

from alembic import op
import sqlalchemy as sa

revision = "v1098_generation_trace_identity"
down_revision = "v1097_escalation_and_financial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "plan_generation_jobs",
        sa.Column("trace_id", sa.String(length=32), nullable=True),
    )
    # Support's entry point is "I have a trace, which generation was it?" as
    # often as the reverse, so the lookup is indexed. Not unique: one trace can
    # legitimately span a resumed generation's attempts.
    op.create_index(
        "ix_plan_generation_jobs_trace_id",
        "plan_generation_jobs",
        ["trace_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_plan_generation_jobs_trace_id", table_name="plan_generation_jobs")
    op.drop_column("plan_generation_jobs", "trace_id")
