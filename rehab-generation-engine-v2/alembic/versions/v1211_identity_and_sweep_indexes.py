"""v1211: two identities the database now holds, and the indexes two sweeps need.

Identities (measured on the deployed v1208 schema, preview and staging, 2026-10-09:
neither existed, and both tables were written select-then-insert):

* ``uq_plan_delivery_confirmation_plan_patient`` -- one delivery lifecycle per
  (plan, patient). Concurrent POST /plans/{id}/delivery/opened and /acknowledge
  each inserted a row; GET /plans/{id}/delivery and set-start-date read
  ``.first()``, so an acknowledged plan could be read as unacknowledged.
* ``uq_patients_user_clinic`` -- one enrollment per (account, clinic), for rows
  that have an account (a chart without a login, user_id NULL, is not an
  identity collision). Concurrent POST /patients for one existing account split
  the chart across two enrollments.

Existing duplicates are NOT merged or deleted here: a second enrollment holds
clinical rows and a second delivery record holds a patient's acknowledgement,
and which one is true is a decision, not a migration. The upgrade refuses and
names the counts (preview and staging: 0 and 0 on 2026-10-09).

Sweep indexes (ISOLATED-PG at 100k jobs / 2M events / 1.2M calls on the deployed
schema; staging pg_stat_statements since 2026-09-14 for the call counts):

* ``ix_plan_jobs_succeeded_completed`` (completed_at, id) WHERE status='succeeded'
  and ``ix_plan_generation_events_job_type`` (job_id, event_type): the
  completion-notice reconcile (77,749 runs) hashed every acknowledgement event
  and filtered every succeeded job, 88 ms -> 8.9 ms. (job_id, event_type) also
  serves every per-job event-type lookup the worker makes (free claims, latest
  manual retry, boundary count, wait events).
* ``ix_plan_calls_started_at``: the usage replay sweep (14,984 runs) scanned the
  whole call ledger for its 48-hour window, 86 ms -> 4.4 ms.

Cascade-key indexes: the 12 foreign keys from patients, plan_generation_jobs and
rehab_plans with ON DELETE CASCADE / SET NULL and no supporting index (erasure
and retention deletes scanned each child table once per deleted parent).

Built inside the migration's transaction (as v1130/v1170), behind a bounded table
lock on PostgreSQL. Downgrade drops every index this revision created.

Revision ID: v1211_identity_and_sweep_indexes
Revises: v1210_owner_approved_sources
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import inspect, text

revision = "v1211_identity_and_sweep_indexes"
down_revision = "v1210_owner_approved_sources"
branch_labels = None
depends_on = None

# (name, table, columns, unique, predicate or None, duplicate probe or None)
_INDEXES = (
    (
        "uq_plan_delivery_confirmation_plan_patient",
        "plan_delivery_confirmation",
        ["plan_id", "patient_id"],
        True,
        None,
        "SELECT count(*) FROM (SELECT plan_id, patient_id FROM plan_delivery_confirmation "
        "GROUP BY plan_id, patient_id HAVING count(*) > 1) duplicated",
    ),
    (
        "uq_patients_user_clinic",
        "patients",
        ["user_id", "clinic_id"],
        True,
        "user_id IS NOT NULL",
        "SELECT count(*) FROM (SELECT user_id, clinic_id FROM patients WHERE user_id IS NOT NULL "
        "GROUP BY user_id, clinic_id HAVING count(*) > 1) duplicated",
    ),
    (
        "ix_plan_jobs_succeeded_completed",
        "plan_generation_jobs",
        ["completed_at", "id"],
        False,
        "status = 'succeeded'",
        None,
    ),
    ("ix_plan_generation_events_job_type", "plan_generation_events", ["job_id", "event_type"], False, None, None),
    ("ix_plan_calls_started_at", "plan_generation_calls", ["started_at"], False, None, None),
    # Every ON DELETE CASCADE / SET NULL key from patients, plan_generation_jobs or
    # rehab_plans that no index supported (deployed v1208, preview == staging,
    # 12 keys; 11 indexed here -- superseded_task_backfill_archive is v1187's
    # one-time archive, owned and re-created by v1187, never written at runtime,
    # 0 rows on staging and preview). Without one, each deleted parent row makes PostgreSQL scan the
    # whole child table: erasing one patient's two jobs over 500k media rows and
    # 100k imports took 85.6 ms, 1.2 ms with the job_id indexes (ISOLATED-PG).
    *(
        (f"ix_{table}_{column}", table, [column], False, None, None)
        for table, column in (
            ("plan_generation_media", "job_id"),
            ("plan_media_imports", "job_id"),
            ("patient_education_reviews", "patient_id"),
            ("patient_education_reviews", "job_id"),
            ("patient_education_reviews", "plan_id"),
            ("plan_activation_receipts", "patient_id"),
            ("cross_clinic_access", "origin_patient_id"),
            ("cross_clinic_access", "viewing_patient_id"),
            ("plan_visibility_rules", "plan_id"),
            ("mdt_plan_change_proposals", "current_plan_id"),
            ("mdt_plan_change_proposals", "resulting_plan_id"),
        )
    ),
)


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(inspect(bind).get_table_names())
    postgres = bind.dialect.name == "postgresql"
    if postgres:
        bind.execute(text("SET LOCAL lock_timeout = '5s'"))
    for name, table, columns, unique, predicate, probe in _INDEXES:
        if table not in tables:
            continue
        if postgres:
            bind.execute(text(f"LOCK TABLE {table} IN SHARE ROW EXCLUSIVE MODE"))
        if probe is not None:
            found = int(bind.execute(text(probe)).scalar() or 0)
            if found:
                raise RuntimeError(
                    f"v1211: {found} {table} key(s) {tuple(columns)} already hold more than one row; "
                    "they are not merged by a migration -- reconcile them, then upgrade"
                )
        present = {ix.get("name") for ix in inspect(bind).get_indexes(table)}
        if name in present:
            continue
        where = text(predicate) if predicate else None
        op.create_index(
            name, table, columns, unique=unique, postgresql_where=where, sqlite_where=where
        )


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(inspect(bind).get_table_names())
    for name, table, *_ in reversed(_INDEXES):
        if table not in tables:
            continue
        if name in {ix.get("name") for ix in inspect(bind).get_indexes(table)}:
            op.drop_index(name, table_name=table)
