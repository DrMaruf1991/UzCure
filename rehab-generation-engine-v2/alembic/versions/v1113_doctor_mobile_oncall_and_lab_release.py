"""Doctor on-call switch, and review-and-release for lab results.

Two columns families the doctor mobile app needs and the schema had no place
for:

``notification_preferences.on_call`` — the doctor settings screen offers an
on-call toggle. Quiet hours already suppress every non-critical push
(``notification_router._passes_preferences``); a clinician actually holding the
bleep needs the window off without erasing the times they will want back
tomorrow. A boolean beside the window says "not tonight" without destroying the
setting, which deleting the times would.

``patient_lab_results.reviewed_*/released_at`` — a result was visible to the
patient the instant it was inserted, because visibility had no gate to hold it
behind. A clinician could not review an abnormal value before the patient read
it on their phone.

BACKFILL IS THE WHOLE RISK HERE. Every existing row is stamped released at its
creation time in the same statement that adds the column: without that, adding
a release gate would retroactively HIDE every result every patient can already
see, which is a data-loss-shaped regression even though no row is deleted.
"""

import sqlalchemy as sa
from alembic import op

revision = "v1113_doctor_mobile_oncall_and_lab_release"
down_revision = "v1112_rehab_workflow_rls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notification_preferences",
        sa.Column("on_call", sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    op.add_column(
        "patient_lab_results", sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("patient_lab_results", sa.Column("reviewed_by", sa.Integer(), nullable=True))
    op.add_column(
        "patient_lab_results", sa.Column("released_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("patient_lab_results", sa.Column("release_note", sa.String(500), nullable=True))

    # Grandfather every existing result. See the module docstring: an
    # un-backfilled release gate is a silent mass-hide of data patients have
    # already seen.
    op.execute(
        "UPDATE patient_lab_results SET released_at = COALESCE(created_at, CURRENT_TIMESTAMP) "
        "WHERE released_at IS NULL"
    )

    op.create_index("ix_patient_lab_results_released_at", "patient_lab_results", ["released_at"])


def downgrade() -> None:
    op.drop_index("ix_patient_lab_results_released_at", table_name="patient_lab_results")
    op.drop_column("patient_lab_results", "release_note")
    op.drop_column("patient_lab_results", "released_at")
    op.drop_column("patient_lab_results", "reviewed_by")
    op.drop_column("patient_lab_results", "reviewed_at")
    op.drop_column("notification_preferences", "on_call")
