"""v1187: a plan replaced by a delivered revision before R2 was fixed is expired, and its future open tasks go.

Audit 2026-10-06 (R2). Until the R2 fix, `plan_writer._mark_delivered_sync` superseded the prior plan by
clearing `is_current_version` only, so the replaced row kept its in-force status, and the future open tasks
re-created for it afterwards stayed listed by date-only readers. Delivery now expires the replaced plan in
the same transaction; this revision applies the same rule, once, to rows written before it.

Selection (the relation delivery itself uses -- one current plan per (patient, clinic), unique index
`uq_rehab_plans_one_current_per_patient_clinic` -- because `parent_plan_id` was NULL on every v2 plan
delivered before lineage was recorded):

* plan: `is_current_version` false; status in lifecycle.ACTIVE_STATUSES (approved, delivered, active,
  paused), the set delivery now expires; it had been in force (`delivered_at` set, or status delivered,
  active or paused -- an approved plan never delivered is a candidate awaiting delivery and is left alone);
  and its (patient, clinic) has a current plan other than itself. Status becomes `expired`.
* task: belongs to such a plan; status NOT IN ('completed', 'flagged', 'skipped') and
  `scheduled_date >= CURRENT_DATE` -- delivery's own deletion rule, character for character; and no
  foreign key row references it (a referencing row would be altered by the delete and the downgrade could
  not restore it exactly; such a task is kept and is still refused by the start/complete guard).

Reversible: every changed plan (id, prior status, prior updated_at) and every deleted task (the whole row,
`to_jsonb`) is archived in `superseded_plan_backfill_archive` / `superseded_task_backfill_archive`, owned by
the migration role with every grant revoked (no application role reads them). Each archive row
references its plan ON DELETE CASCADE: erasing or retiring a plan (and so its patient) erases what is
archived for it, so the archive never outlives the patient data it copies. The downgrade puts back a
plan's status and updated_at only while it is still `expired` (a later change is kept), re-inserts each
archived task whose id is free and whose plan and plan exercise still exist (a plan deleted since takes its
tasks with it, as it would have), and drops both archives. Idempotent: a second upgrade selects nothing new.

PostgreSQL only (to_jsonb / jsonb_populate_record); on any other dialect it does nothing -- the deployed
databases are PostgreSQL, SQLite is a test dialect with no pre-R2 rows.

Revision ID: v1187_replaced_plans_are_expired
Revises: v1186_contraindications_none_placeholder_is_not_recorded
"""

from sqlalchemy import text

from alembic import op

revision = "v1187_replaced_plans_are_expired"
down_revision = "v1186_contraindications_none_placeholder_is_not_recorded"
branch_labels = None
depends_on = None

PLANS = "superseded_plan_backfill_archive"
TASKS = "superseded_task_backfill_archive"

# lifecycle.ACTIVE_STATUSES as of this revision (frozen: DD-9, no live app import).
IN_FORCE = ("approved", "delivered", "active", "paused")
WAS_DELIVERED = ("delivered", "active", "paused")

_REPLACED = f"""
    p.is_current_version = false
    AND p.status IN {IN_FORCE!r}
    AND (p.delivered_at IS NOT NULL OR p.status IN {WAS_DELIVERED!r})
    AND EXISTS (
        SELECT 1 FROM rehab_plans c
         WHERE c.patient_id = p.patient_id
           AND c.clinic_id = p.clinic_id
           AND c.is_current_version = true
           AND c.id <> p.id
    )
"""


def _referencing_keys(bind) -> list[tuple[str, str]]:
    """(table, column) of every single-column foreign key that references daily_tasks.id."""
    rows = bind.execute(
        text(
            """
            SELECT quote_ident(n.nspname) || '.' || quote_ident(cl.relname), quote_ident(a.attname)
              FROM pg_constraint k
              JOIN pg_class cl ON cl.oid = k.conrelid
              JOIN pg_namespace n ON n.oid = cl.relnamespace
              JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]
             WHERE k.contype = 'f'
               AND k.confrelid = 'public.daily_tasks'::regclass
               AND array_length(k.conkey, 1) = 1
             ORDER BY 1, 2
            """
        )
    ).fetchall()
    return [(r[0], r[1]) for r in rows]


def _private(bind, table: str) -> None:
    """Revoke every grant on the archive except the owner's own (default privileges grant the API roles)."""
    quote = bind.dialect.identifier_preparer.quote
    bind.execute(text(f"REVOKE ALL ON public.{table} FROM PUBLIC"))
    grantees = bind.execute(
        text(
            """
            SELECT DISTINCT r.rolname
              FROM pg_class c
              CROSS JOIN LATERAL aclexplode(c.relacl) acl
              JOIN pg_roles r ON r.oid = acl.grantee
             WHERE c.oid = to_regclass(:t) AND acl.grantee <> c.relowner
            """
        ),
        {"t": f"public.{table}"},
    ).scalars().all()
    for role in grantees:
        bind.execute(text(f"REVOKE ALL ON public.{table} FROM {quote(role)}"))


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    bind.execute(
        text(
            f"""
            CREATE TABLE IF NOT EXISTS public.{PLANS} (
                plan_id integer PRIMARY KEY REFERENCES rehab_plans(id) ON DELETE CASCADE,
                prior_status varchar(50) NOT NULL,
                prior_updated_at timestamptz,
                archived_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
    )
    bind.execute(
        text(
            f"""
            CREATE TABLE IF NOT EXISTS public.{TASKS} (
                task_id integer PRIMARY KEY,
                plan_id integer NOT NULL REFERENCES rehab_plans(id) ON DELETE CASCADE,
                row_data jsonb NOT NULL,
                archived_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
    )
    _private(bind, PLANS)
    _private(bind, TASKS)

    unreferenced = "".join(
        f" AND NOT EXISTS (SELECT 1 FROM {table} r WHERE r.{column} = dt.id)"
        for table, column in _referencing_keys(bind)
    )
    open_future = (
        "dt.status NOT IN ('completed', 'flagged', 'skipped') AND dt.scheduled_date >= CURRENT_DATE"
    )

    # Tasks first: they are selected through their plan's pre-expiry status.
    bind.execute(
        text(
            f"""
            INSERT INTO public.{TASKS} (task_id, plan_id, row_data)
            SELECT dt.id, dt.plan_id, to_jsonb(dt)
              FROM daily_tasks dt
              JOIN rehab_plans p ON p.id = dt.plan_id
             WHERE {_REPLACED} AND {open_future}{unreferenced}
            ON CONFLICT (task_id) DO NOTHING
            """
        )
    )
    bind.execute(
        text(
            f"""
            DELETE FROM daily_tasks dt
             USING public.{TASKS} a
             WHERE a.task_id = dt.id
            """
        )
    )
    bind.execute(
        text(
            f"""
            INSERT INTO public.{PLANS} (plan_id, prior_status, prior_updated_at)
            SELECT p.id, p.status, p.updated_at FROM rehab_plans p WHERE {_REPLACED}
            ON CONFLICT (plan_id) DO NOTHING
            """
        )
    )
    bind.execute(
        text(
            f"""
            UPDATE rehab_plans p
               SET status = 'expired', updated_at = now()
              FROM public.{PLANS} a
             WHERE a.plan_id = p.id AND p.status = a.prior_status
            """
        )
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    if bind.execute(text(f"SELECT to_regclass('public.{PLANS}')")).scalar() is not None:
        bind.execute(
            text(
                f"""
                UPDATE rehab_plans p
                   SET status = a.prior_status, updated_at = a.prior_updated_at
                  FROM public.{PLANS} a
                 WHERE a.plan_id = p.id AND p.status = 'expired'
                """
            )
        )
    if bind.execute(text(f"SELECT to_regclass('public.{TASKS}')")).scalar() is not None:
        bind.execute(
            text(
                f"""
                INSERT INTO daily_tasks
                SELECT (jsonb_populate_record(NULL::daily_tasks, a.row_data)).*
                  FROM public.{TASKS} a
                 WHERE NOT EXISTS (SELECT 1 FROM daily_tasks d WHERE d.id = a.task_id)
                   AND EXISTS (SELECT 1 FROM rehab_plans p WHERE p.id = a.plan_id)
                   AND (a.row_data->>'plan_exercise_id' IS NULL OR EXISTS (
                        SELECT 1 FROM plan_exercises e WHERE e.id = (a.row_data->>'plan_exercise_id')::int))
                 ORDER BY a.task_id
                """
            )
        )
    bind.execute(text(f"DROP TABLE IF EXISTS public.{TASKS}"))
    bind.execute(text(f"DROP TABLE IF EXISTS public.{PLANS}"))
