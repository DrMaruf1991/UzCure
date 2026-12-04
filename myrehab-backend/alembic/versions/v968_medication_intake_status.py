"""v968: medication intake status (taken | skipped).

- medication_intake_logs.status (VARCHAR(10)) — taken | skipped.
- Existing rows default to 'taken' (all prior logs represent intake events).
"""

from alembic import op
import sqlalchemy as sa


revision = "v968_medication_intake_status"
down_revision = "v967_medication_dose_slots"
branch_labels = None
depends_on = None


def _existing_columns(table: str) -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    cols = _existing_columns("medication_intake_logs")
    if "status" not in cols:
        op.add_column(
            "medication_intake_logs",
            sa.Column(
                "status",
                sa.String(length=10),
                nullable=False,
                server_default="taken",
            ),
        )
        op.create_check_constraint(
            "ck_medication_intake_logs_status",
            "medication_intake_logs",
            "status IN ('taken', 'skipped')",
        )


def downgrade() -> None:
    op.drop_constraint(
        "ck_medication_intake_logs_status",
        "medication_intake_logs",
        type_="check",
    )
    op.drop_column("medication_intake_logs", "status")
