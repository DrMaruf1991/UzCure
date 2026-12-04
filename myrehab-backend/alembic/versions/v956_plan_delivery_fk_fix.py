"""v956 — fix plan_delivery_confirmation.plan_id FK target

The DB had ``plan_delivery_confirmation.plan_id`` as ``uuid`` referencing
``evidence_ledger(plan_id)``. The ORM model and existing endpoint use
``Integer`` referencing ``rehab_plans(id)``. Stage K depends on the
integer/rehab_plans pairing because approval emits an integer plan_id.

The table is empty in dev/prod (verified 2026-05-05), so we drop and
recreate the column with the correct type + FK rather than attempting an
in-place USING cast (uuid → integer is not generally safe).
"""

from alembic import op
import sqlalchemy as sa


revision = "v956_plan_delivery_fk_fix"
down_revision = "v955_plan_jobs_approval_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DELETE FROM plan_delivery_confirmation")
    op.drop_constraint(
        "plan_delivery_confirmation_plan_id_fkey",
        "plan_delivery_confirmation",
        type_="foreignkey",
    )
    op.execute(
        "ALTER TABLE plan_delivery_confirmation "
        "ALTER COLUMN plan_id TYPE integer USING NULL"
    )
    op.execute(
        "ALTER TABLE plan_delivery_confirmation "
        "ALTER COLUMN plan_id SET NOT NULL"
    )
    op.create_foreign_key(
        "plan_delivery_confirmation_plan_id_fkey",
        "plan_delivery_confirmation",
        "rehab_plans",
        ["plan_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_plan_delivery_confirmation_plan_id",
        "plan_delivery_confirmation",
        ["plan_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_plan_delivery_confirmation_plan_id",
        table_name="plan_delivery_confirmation",
    )
    op.drop_constraint(
        "plan_delivery_confirmation_plan_id_fkey",
        "plan_delivery_confirmation",
        type_="foreignkey",
    )
    op.execute(
        "ALTER TABLE plan_delivery_confirmation "
        "ALTER COLUMN plan_id TYPE uuid USING NULL"
    )
    op.create_foreign_key(
        "plan_delivery_confirmation_plan_id_fkey",
        "plan_delivery_confirmation",
        "evidence_ledger",
        ["plan_id"],
        ["plan_id"],
    )
