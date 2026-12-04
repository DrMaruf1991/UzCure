"""v1074_generation_episode

Generation episodes (v7 section 20).

`plan_generation_jobs.attempt_count` already exists and means something else:
how many times a crashed PROCESS may resume one job. This adds the clinician's
budget -- two attempts at one clinical question -- which is what section 20
actually bounds.

The three new columns on plan_generation_jobs are nullable because every
existing job predates episodes. A NULL episode_id means "made before this
existed", not "belongs to no episode", and nothing backfills them: inventing an
episode boundary for historical jobs would fabricate a clinical narrative that
never happened.

Revision ID: v1074_generation_episode
Revises: v1073_care_transition_packet
"""

import sqlalchemy as sa
from alembic import op

revision = "v1074_generation_episode"
down_revision = "v1073_care_transition_packet"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plan_generation_episodes",
        sa.Column("id", sa.Integer(), primary_key=True),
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
        sa.Column("opened_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("episode_type", sa.String(length=20), nullable=False, server_default="initial"),
        sa.Column("sequence", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="open"),
        sa.Column("attempt_limit", sa.Integer(), nullable=False, server_default="2"),
        sa.Column(
            "supersedes_episode_id",
            sa.Integer(),
            sa.ForeignKey("plan_generation_episodes.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("refresh_reason", sa.Text(), nullable=True),
        sa.Column("accepted_plan_id", sa.Integer(), nullable=True),
        sa.Column(
            "opened_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closure_note", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "episode_type IN ('initial', 'refreshed')", name="ck_generation_episode_type"
        ),
        sa.CheckConstraint(
            "status IN ('open', 'accepted', 'exhausted', 'superseded', 'cancelled')",
            name="ck_generation_episode_status",
        ),
        sa.CheckConstraint("attempt_limit >= 1", name="ck_generation_episode_limit"),
        sa.CheckConstraint("sequence >= 1", name="ck_generation_episode_sequence"),
    )
    op.create_index(
        "ix_plan_generation_episodes_patient_id", "plan_generation_episodes", ["patient_id"]
    )
    op.create_index(
        "ix_plan_generation_episodes_clinic_id", "plan_generation_episodes", ["clinic_id"]
    )
    op.create_index(
        "ix_plan_generation_episodes_opened_by_user_id",
        "plan_generation_episodes",
        ["opened_by_user_id"],
    )
    op.create_index(
        "ix_plan_generation_episodes_episode_type", "plan_generation_episodes", ["episode_type"]
    )
    op.create_index("ix_plan_generation_episodes_status", "plan_generation_episodes", ["status"])
    op.create_index(
        "ix_plan_generation_episodes_accepted_plan_id",
        "plan_generation_episodes",
        ["accepted_plan_id"],
    )
    # One patient cannot have two episodes at the same position: "which one is
    # current" must have an answer.
    op.create_index(
        "uq_generation_episode_sequence",
        "plan_generation_episodes",
        ["patient_id", "sequence"],
        unique=True,
    )
    op.create_index(
        "ix_generation_episode_patient_status",
        "plan_generation_episodes",
        ["patient_id", "status"],
    )

    op.add_column("plan_generation_jobs", sa.Column("episode_id", sa.Integer(), nullable=True))
    op.add_column("plan_generation_jobs", sa.Column("attempt_index", sa.Integer(), nullable=True))
    # Why the attempt failed, so a reproducible defect is not spent as retry
    # budget. See NON_TRANSIENT_FAILURES in the model.
    op.add_column(
        "plan_generation_jobs", sa.Column("failure_class", sa.String(length=20), nullable=True)
    )
    op.create_foreign_key(
        "fk_plan_generation_jobs_episode",
        "plan_generation_jobs",
        "plan_generation_episodes",
        ["episode_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_plan_generation_jobs_episode_id", "plan_generation_jobs", ["episode_id"])


def downgrade() -> None:
    op.drop_index("ix_plan_generation_jobs_episode_id", table_name="plan_generation_jobs")
    op.drop_constraint(
        "fk_plan_generation_jobs_episode", "plan_generation_jobs", type_="foreignkey"
    )
    op.drop_column("plan_generation_jobs", "failure_class")
    op.drop_column("plan_generation_jobs", "attempt_index")
    op.drop_column("plan_generation_jobs", "episode_id")
    op.drop_table("plan_generation_episodes")
