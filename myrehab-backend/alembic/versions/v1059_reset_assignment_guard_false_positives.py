"""Reset assignment telemetry after correcting SET-clause false positives.

Revision ID: v1059_reset_assignment_guard_false_positives
Revises: v1058_encrypt_remaining_phi_inplace
Create Date: 2026-08-11

The original runtime classifier scanned an entire UPDATE statement. Assigning
``status = 'active'`` in SET therefore looked like a live-assignment WHERE
filter, producing 85 false unguarded events in production. Counters are
operational telemetry, not clinical/business data, and cannot be corrected by
subtracting a guessed amount. Reset them once when the corrected classifier is
deployed so subsequent health reflects only statements classified by the new
semantics.
"""

from alembic import op
import sqlalchemy as sa


revision = "v1059_reset_assignment_guard_false_positives"
down_revision = "v1058_encrypt_remaining_phi_inplace"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "assignment_guard_stats" not in inspector.get_table_names():
        return
    bind.execute(
        sa.text(
            """
            UPDATE assignment_guard_stats
            SET observed = 0,
                guarded = 0,
                unguarded = 0,
                samples = CAST('[]' AS JSONB),
                updated_at = now()
            WHERE id = 1
            """
        )
    )


def downgrade() -> None:
    # Operational counters cannot be reconstructed after reset. Downgrade is a
    # deliberate no-op; no clinical or business data was removed.
    pass
