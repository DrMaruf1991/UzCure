"""v967: medication dose slots + per-slot intake uniqueness.

- patient_medications.dose_times (TEXT[]) — doctor-editable HH:MM slots per day.
- patient_medications.notes — doctor free-text instructions.
- medication_intake_logs.slot (VARCHAR(5)) + intake_date (DATE) for per-slot dedup.
- Unique (medication_id, intake_date, slot) prevents double-taps.
"""

from alembic import op
import sqlalchemy as sa


revision = "v967_medication_dose_slots"
down_revision = "v966_user_sessions_last_seen"
branch_labels = None
depends_on = None


def _existing_columns(table: str) -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    # medication_intake_logs is a create_all-managed table — no migration creates
    # it. On a from-base build it is absent here, so create its base shape before
    # the column/constraint changes below operate on it.
    if not sa.inspect(bind).has_table("medication_intake_logs"):
        op.create_table(
            "medication_intake_logs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "medication_id",
                sa.Integer(),
                sa.ForeignKey("patient_medications.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "patient_id",
                sa.Integer(),
                sa.ForeignKey("patients.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "clinic_id",
                sa.Integer(),
                sa.ForeignKey("clinics.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "taken_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
            ),
        )
        op.create_index(
            "ix_medication_intake_logs_patient_taken",
            "medication_intake_logs",
            ["patient_id", "taken_at"],
        )

    pm_cols = _existing_columns("patient_medications")
    if "dose_times" not in pm_cols:
        op.add_column(
            "patient_medications",
            sa.Column("dose_times", sa.JSON(), nullable=True),
        )
    if "notes" not in pm_cols:
        op.add_column(
            "patient_medications",
            sa.Column("notes", sa.Text(), nullable=True),
        )

    intake_cols = _existing_columns("medication_intake_logs")
    if "slot" not in intake_cols:
        op.add_column(
            "medication_intake_logs",
            sa.Column(
                "slot",
                sa.String(length=5),
                nullable=False,
                server_default="",
            ),
        )
    if "intake_date" not in intake_cols:
        op.add_column(
            "medication_intake_logs",
            sa.Column(
                "intake_date",
                sa.Date(),
                nullable=False,
                server_default=sa.func.current_date(),
            ),
        )
    # Backfill intake_date from existing taken_at so the dedupe constraint
    # below treats legacy rows correctly.
    op.execute(
        "UPDATE medication_intake_logs "
        "SET intake_date = (taken_at AT TIME ZONE 'UTC' AT TIME ZONE '+05:00')::date "
        "WHERE intake_date = CURRENT_DATE"
    )
    # Legacy rows had slot='' which collides under the new unique constraint
    # when a patient logged the same med multiple times in a day. Keep the
    # earliest row per (med, date) for slot='' and delete the rest.
    op.execute(
        """
        DELETE FROM medication_intake_logs
        WHERE id IN (
            SELECT id FROM (
                SELECT id,
                       ROW_NUMBER() OVER (
                           PARTITION BY medication_id, intake_date, slot
                           ORDER BY taken_at, id
                       ) AS rn
                FROM medication_intake_logs
            ) t
            WHERE t.rn > 1
        )
        """
    )
    op.create_unique_constraint(
        "uq_medication_intake_logs_med_slot_date",
        "medication_intake_logs",
        ["medication_id", "intake_date", "slot"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_medication_intake_logs_med_slot_date",
        "medication_intake_logs",
        type_="unique",
    )
    op.drop_column("medication_intake_logs", "intake_date")
    op.drop_column("medication_intake_logs", "slot")
    op.drop_column("patient_medications", "notes")
    op.drop_column("patient_medications", "dose_times")
    # The upgrade creates medication_intake_logs when no migration has (a
    # database built from this chain). Left behind, its foreign key to clinics
    # stopped v106's downgrade and with it `alembic downgrade base` (E5). An
    # empty table is dropped (nothing is lost); a table holding intake records
    # (a legacy create_all database) is kept.
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM medication_intake_logs LIMIT 1")).first() is None:
        op.drop_table("medication_intake_logs")
