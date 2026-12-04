"""v1021_index_unindexed_foreign_keys — index hot/high-volume unindexed FKs.

Postgres does NOT auto-create an index on a foreign-key column. An unindexed FK
hurts twice: (1) reads that filter/join on it fall back to sequential scans, and
(2) every UPDATE/DELETE of the PARENT row must sequentially scan the child table
to enforce the constraint — taking a row-share lock the whole time. On a
multi-tenant clinical DB that is a real scale and lock-contention risk.

A live-schema audit (CREATE INDEX-less FK columns vs every index left-prefix)
found 29 unindexed FKs. This migration indexes the ones that are on a hot read
path, on a high-volume table, or reference a frequently-mutated parent
(users / patients / plans / plan_exercises) — the cases where the cost is real:

  - patients.user_id            : the per-patient access guard and every
                                  "my patient record" lookup filter on user_id;
                                  user rows get updated.
  - caregiver_links.patient_id  : access-guard caregiver branch + "caregivers
                                  for this patient".
  - progress_snapshots.patient_id
  - daily_tasks.plan_exercise_id / .logged_by_user_id / .assisted_by_caregiver_link_id
                                  : daily_tasks is the highest-volume table; a
                                  plan_exercise / user / caregiver_link delete
                                  scans it without these.
  - doctor_signoffs.plan_id
  - plan_expiration.plan_id      : the expiration sweep + plan deletes.
  - task_schedules.plan_id / .plan_exercise_id
  - medication_intake_logs.clinic_id : tenant filter + RLS on a log table.
  - mdt_case_decisions.linked_plan_id

Deferred deliberately (low table volume + rarely-filtered "who did X" audit
columns where an index would add write cost for negligible benefit): doctors.
verified_by_user_id, plan_generation_jobs.approved_by_id, plan_visibility_rules.
updated_by, provider_credit_topups.set_by_user_id, cross_clinic_access.* (low
volume; the hot grant read is already covered by the (viewing_clinic_id,
origin_patient_id) composite), mdt_case_access_requests.*, mdt_case_invitations.*,
doctor_clinical_case_completions.case_id.

Built CONCURRENTLY (autocommit_block) so the index build never locks the hot
tables on a populated production database. Idempotent (IF NOT EXISTS).
"""

from alembic import op


revision = "v1021_index_unindexed_foreign_keys"
down_revision = "v1020_drop_dead_split_tables"
branch_labels = None
depends_on = None


# (index_name, table, column-expression)
_INDEXES = [
    ("ix_patients_user_id", "patients", "user_id"),
    ("ix_caregiver_links_patient_id", "caregiver_links", "patient_id"),
    ("ix_progress_snapshots_patient_id", "progress_snapshots", "patient_id"),
    ("ix_daily_tasks_plan_exercise_id", "daily_tasks", "plan_exercise_id"),
    ("ix_daily_tasks_logged_by_user_id", "daily_tasks", "logged_by_user_id"),
    (
        "ix_daily_tasks_assisted_by_caregiver_link_id",
        "daily_tasks",
        "assisted_by_caregiver_link_id",
    ),
    ("ix_doctor_signoffs_plan_id", "doctor_signoffs", "plan_id"),
    ("ix_plan_expiration_plan_id", "plan_expiration", "plan_id"),
    ("ix_task_schedules_plan_id", "task_schedules", "plan_id"),
    ("ix_task_schedules_plan_exercise_id", "task_schedules", "plan_exercise_id"),
    ("ix_medication_intake_logs_clinic_id", "medication_intake_logs", "clinic_id"),
    ("ix_mdt_case_decisions_linked_plan_id", "mdt_case_decisions", "linked_plan_id"),
]


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, table, col in _INDEXES:
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {table} ({col})")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, _table, _col in _INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
