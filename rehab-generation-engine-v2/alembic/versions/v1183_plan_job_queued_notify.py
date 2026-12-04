"""v1183: PostgreSQL announces every generation job that becomes queued (RC-8).

A job queued by another process waited for the dispatcher's 5 s idle poll: its wake is
an in-process asyncio.Event. This trigger sends `pg_notify('plan_generation_job_queued',
id)` whenever a row is inserted as, or updated to, `queued`; PostgreSQL delivers it at
commit (never for a rolled-back enqueue) to every process LISTENing
(app/features/plan_generation/jobs/queue_wake.py). A trigger, not an application call, so
every path that queues a job is covered: the API, a retry, the recovery sweep, a script.

Self-contained (DD-9). PostgreSQL only.

Revision ID: v1183_plan_job_queued_notify
Revises: v1182_generation_admission_counts_every_clinic
"""

from alembic import op

revision = "v1183_plan_job_queued_notify"
down_revision = "v1182_generation_admission_counts_every_clinic"
branch_labels = None
depends_on = None

FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION public.plan_generation_job_queued_notify() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_catalog.pg_notify('plan_generation_job_queued', NEW.id::text);
    RETURN NULL;
END;
$$
"""

TRIGGER_SQL = """
CREATE TRIGGER plan_generation_job_queued_notify
AFTER INSERT OR UPDATE OF status ON public.plan_generation_jobs
FOR EACH ROW WHEN (NEW.status = 'queued')
EXECUTE FUNCTION public.plan_generation_job_queued_notify()
"""


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(FUNCTION_SQL)
    op.execute("DROP TRIGGER IF EXISTS plan_generation_job_queued_notify ON public.plan_generation_jobs")
    op.execute(TRIGGER_SQL)


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP TRIGGER IF EXISTS plan_generation_job_queued_notify ON public.plan_generation_jobs")
    op.execute("DROP FUNCTION IF EXISTS public.plan_generation_job_queued_notify()")
