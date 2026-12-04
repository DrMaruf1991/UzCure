"""v991_daily_tasks_clinic_id_not_null — enforce tenant scope on daily_tasks.

daily_tasks.clinic_id was nullable (legacy). Rows born with NULL clinic_id
were silently filtered out by the strict tenant filter, so exercises vanished
from the patient app while the plan looked delivered. Every creation site now
sets clinic_id; this makes the DB reject any future NULL so the bug can never
recur silently — a forgotten clinic_id becomes a loud IntegrityError.

PRE-REQUISITE: run `app/scripts/backfill_daily_task_clinic_id.py --apply`
first so no NULL rows remain, otherwise this ALTER fails. Schedule off-hours —
SET NOT NULL takes a brief ACCESS EXCLUSIVE lock while it validates the column.
"""
from alembic import op
import sqlalchemy as sa


revision = "v991_daily_tasks_clinic_id_not_null"
down_revision = "v990_exercise_reminder_times"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "daily_tasks",
        "clinic_id",
        existing_type=sa.Integer(),
        nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "daily_tasks",
        "clinic_id",
        existing_type=sa.Integer(),
        nullable=True,
    )
