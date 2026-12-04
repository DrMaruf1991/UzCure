"""v1065: link exercise outcomes to patient, plan, and prescription.

Legacy rows remain nullable because their missing provenance cannot be inferred.
All new API writes populate these links from the approved current plan.
"""

import sqlalchemy as sa
from alembic import op

revision = "v1065_link_exercise_outcomes_to_prescriptions"
down_revision = "v1064_remove_visibility_threshold_defaults"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("exercise_session_results", sa.Column("patient_id", sa.Integer(), nullable=True))
    op.add_column("exercise_session_results", sa.Column("plan_id", sa.Integer(), nullable=True))
    op.add_column(
        "exercise_session_results", sa.Column("plan_exercise_id", sa.Integer(), nullable=True)
    )
    op.create_foreign_key(
        "fk_esr_patient_id", "exercise_session_results", "patients", ["patient_id"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        "fk_esr_plan_id", "exercise_session_results", "rehab_plans", ["plan_id"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        "fk_esr_plan_exercise_id", "exercise_session_results", "plan_exercises", ["plan_exercise_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index("ix_esr_patient_id", "exercise_session_results", ["patient_id"])
    op.create_index("ix_esr_plan_id", "exercise_session_results", ["plan_id"])
    op.create_index("ix_esr_plan_exercise_id", "exercise_session_results", ["plan_exercise_id"])


def downgrade() -> None:
    op.drop_index("ix_esr_plan_exercise_id", table_name="exercise_session_results")
    op.drop_index("ix_esr_plan_id", table_name="exercise_session_results")
    op.drop_index("ix_esr_patient_id", table_name="exercise_session_results")
    op.drop_constraint("fk_esr_plan_exercise_id", "exercise_session_results", type_="foreignkey")
    op.drop_constraint("fk_esr_plan_id", "exercise_session_results", type_="foreignkey")
    op.drop_constraint("fk_esr_patient_id", "exercise_session_results", type_="foreignkey")
    op.drop_column("exercise_session_results", "plan_exercise_id")
    op.drop_column("exercise_session_results", "plan_id")
    op.drop_column("exercise_session_results", "patient_id")
