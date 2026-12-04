"""v1220: provider-call accounting survives job and patient deletion; its payload is erased (ROOT-LEDGER S6).

Root. v1150 made `plan_generation_calls.generation_job_id -> plan_generation_jobs ON DELETE
CASCADE` (and v1191 `refresh_id -> plan_presentation_refreshes ON DELETE CASCADE`) so the stored
prompts and responses went with the job. Patient deletion cascades to the patient's jobs
(`plan_generation_jobs.patient_id ... ON DELETE CASCADE`, v1150), so every patient deletion,
retention pass and demo reset deleted the paid-call accounting with the clinical payload:
staging 2026-10-11 `plan_generation_calls` min id 1660, 14 rows left of 1673 written
(staging-probes/S6/before.txt). Spend, tokens and outcomes of 1659 billed provider requests
are gone; the 24-hour cost alert and every job-cost cross-check read a ledger with a hole.

Invariant. A deleted job's accounting row stays (provider, model, stage, tokens, cost,
latency, outcome, timing, build identity); its clinical payload does not (request_json,
response_json, provider_observation_json, prompt_sha). The job reference becomes a
pseudonym `erased:<29 hex of sha256(job id)>` (36 chars, the column width), stable per
job so one job's calls still group, linking to no row.

1. `detach_generation_accounting()` - BEFORE DELETE ON plan_generation_jobs, per row,
   SECURITY DEFINER: in every call row of the job it erases the payload, stamps
   `payload_erased_at` and writes the pseudonym into `job_id`; in every
   `retrieval_embedding_calls` row of the job (no text is stored there) it writes the
   pseudonym into `job_id` and into `ledger_key` where that was the job id. The
   tenant settings are lifted only for these two statements and restored (the job is
   being deleted by a session whose clinic would otherwise reject the pseudonymised row).
2. `generation_job_id` is regenerated as NULL for `erased:` rows (as for `eval:`), so the
   detached rows reference nothing; its FK is NO ACTION (deferred): a job whose calls
   were not detached cannot be deleted, instead of silently taking them along.
3. `fk_plan_call_refresh` becomes ON DELETE SET NULL.

Downgrade refuses while any row has been detached (restoring CASCADE would make the next
deletion destroy accounting again, and the erasure marker would be lost).

Revision ID: v1220_accounting_survives_job_deletion
Revises: v1219_one_notice_per_generation_job
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision = "v1220_accounting_survives_job_deletion"
down_revision = "v1219_one_notice_per_generation_job"
branch_labels = None
depends_on = None

CALLS = "plan_generation_calls"
JOB_FK = "plan_generation_calls_generation_job_id_fkey"
REFRESH_FK = "fk_plan_call_refresh"
INDEX = "ix_plan_calls_generation_job_id"
ERASED_PREFIX = "erased:"
GENERATED_V1150 = "CASE WHEN substr(job_id, 1, 5) = 'eval:' THEN NULL ELSE job_id END"
GENERATED = (
    "CASE WHEN substr(job_id, 1, 5) = 'eval:' OR substr(job_id, 1, 7) = 'erased:' "
    "THEN NULL ELSE job_id END"
)

DETACH_FUNCTION = r"""
CREATE OR REPLACE FUNCTION detach_generation_accounting() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  pseudonym text := 'erased:' || substr(encode(sha256(convert_to(OLD.id, 'UTF8')), 'hex'), 1, 29);
  prior_clinic text := current_setting('app.clinic_id', true);
  prior_bypass text := current_setting('app.bypass_rls', true);
BEGIN
  PERFORM set_config('app.clinic_id', '', true);
  PERFORM set_config('app.bypass_rls', 'on', true);
  UPDATE plan_generation_calls
     SET job_id = pseudonym,
         request_json = NULL,
         response_json = NULL,
         provider_observation_json = NULL,
         prompt_sha = NULL,
         payload_erased_at = now()
   WHERE job_id = OLD.id;
  UPDATE retrieval_embedding_calls
     SET job_id = pseudonym,
         ledger_key = CASE WHEN ledger_key = OLD.id THEN pseudonym ELSE ledger_key END
   WHERE job_id = OLD.id;
  PERFORM set_config('app.clinic_id', coalesce(prior_clinic, ''), true);
  PERFORM set_config('app.bypass_rls', coalesce(prior_bypass, ''), true);
  RETURN OLD;
END $$
"""


def upgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns(CALLS)}
    if "payload_erased_at" not in columns:
        op.add_column(CALLS, sa.Column("payload_erased_at", sa.DateTime(timezone=True), nullable=True))
    if bind.dialect.name != "postgresql":
        return
    bind.execute(text("SET LOCAL lock_timeout = '5s'"))
    # generation_job_id: same values for every existing row (none is `erased:` yet).
    op.drop_constraint(JOB_FK, CALLS, type_="foreignkey")
    op.drop_index(INDEX, table_name=CALLS)
    op.drop_column(CALLS, "generation_job_id")
    op.add_column(
        CALLS, sa.Column("generation_job_id", sa.String(36), sa.Computed(GENERATED, persisted=True), nullable=True)
    )
    op.create_index(INDEX, CALLS, ["generation_job_id"])
    op.create_foreign_key(
        JOB_FK, CALLS, "plan_generation_jobs", ["generation_job_id"], ["id"],
        deferrable=True, initially="DEFERRED",
    )
    op.drop_constraint(REFRESH_FK, CALLS, type_="foreignkey")
    op.create_foreign_key(
        REFRESH_FK, CALLS, "plan_presentation_refreshes", ["refresh_id"], ["id"], ondelete="SET NULL"
    )
    bind.execute(text(DETACH_FUNCTION))
    bind.execute(text("DROP TRIGGER IF EXISTS trg_detach_generation_accounting ON plan_generation_jobs"))
    bind.execute(
        text(
            "CREATE TRIGGER trg_detach_generation_accounting BEFORE DELETE ON plan_generation_jobs "
            "FOR EACH ROW EXECUTE FUNCTION detach_generation_accounting()"
        )
    )


def _refuse_if_accounting_was_detached(bind) -> None:
    if bind.dialect.name == "postgresql":
        bind.execute(text("SET LOCAL app.bypass_rls = 'on'"))
    detached = bind.execute(
        text(f"SELECT count(*) FROM {CALLS} WHERE payload_erased_at IS NOT NULL")
    ).scalar()
    if detached:
        raise RuntimeError(
            f"v1220 downgrade refused: {detached} accounting rows outlived their deleted job; "
            "restoring ON DELETE CASCADE and dropping payload_erased_at would hide that they were erased"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if "payload_erased_at" not in {c["name"] for c in sa.inspect(bind).get_columns(CALLS)}:
        return
    _refuse_if_accounting_was_detached(bind)
    if bind.dialect.name == "postgresql":
        bind.execute(text("DROP TRIGGER IF EXISTS trg_detach_generation_accounting ON plan_generation_jobs"))
        bind.execute(text("DROP FUNCTION IF EXISTS detach_generation_accounting()"))
        op.drop_constraint(REFRESH_FK, CALLS, type_="foreignkey")
        op.create_foreign_key(
            REFRESH_FK, CALLS, "plan_presentation_refreshes", ["refresh_id"], ["id"], ondelete="CASCADE"
        )
        op.drop_constraint(JOB_FK, CALLS, type_="foreignkey")
        op.drop_index(INDEX, table_name=CALLS)
        op.drop_column(CALLS, "generation_job_id")
        op.add_column(
            CALLS,
            sa.Column("generation_job_id", sa.String(36), sa.Computed(GENERATED_V1150, persisted=True), nullable=True),
        )
        op.create_index(INDEX, CALLS, ["generation_job_id"])
        op.create_foreign_key(
            JOB_FK, CALLS, "plan_generation_jobs", ["generation_job_id"], ["id"],
            ondelete="CASCADE", deferrable=True, initially="DEFERRED",
        )
    with op.batch_alter_table(CALLS) as batch:
        batch.drop_column("payload_erased_at")
