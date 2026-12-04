"""create_doctor_study_stats_table

Revision ID: c7d4e1b9a201
Revises: 38a4091d52aa, v098_med11_audit_logs, v700_catchup_32_tables, v810_missing_plan_cols, v811_daily_tasks_guard
Create Date: 2026-04-16 15:15:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "c7d4e1b9a201"
down_revision: Union[str, Sequence[str], None] = (
    "38a4091d52aa",
    "v098_med11_audit_logs",
    "v700_catchup_32_tables",
    "v810_missing_plan_cols",
    "v811_daily_tasks_guard",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS doctor_study_stats (
            id SERIAL PRIMARY KEY,
            doctor_id INTEGER NOT NULL UNIQUE
                REFERENCES doctors(id) ON DELETE CASCADE,
            streak_days INTEGER DEFAULT 0,
            total_answered INTEGER DEFAULT 0,
            correct_answers INTEGER DEFAULT 0,
            accuracy_percent DOUBLE PRECISION DEFAULT 0.0,
            weakest_topic VARCHAR(100),
            best_topic VARCHAR(100),
            last_study_date TIMESTAMP WITH TIME ZONE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_doctor_study_stats_doctor_id ON doctor_study_stats (doctor_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS doctor_study_stats")

