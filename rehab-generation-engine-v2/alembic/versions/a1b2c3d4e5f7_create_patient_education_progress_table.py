"""create_patient_education_progress_table

Revision ID: a1b2c3d4e5f7
Revises: f1c2d3e4a5b6
Create Date: 2026-04-18 10:30:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e5f7"
down_revision: Union[str, Sequence[str], None] = "f1c2d3e4a5b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS patient_education_progress (
            id SERIAL PRIMARY KEY,
            patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
            education_entry_id INTEGER NOT NULL REFERENCES education_registry(id) ON DELETE CASCADE,
            read_count INTEGER NOT NULL DEFAULT 1,
            first_read_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            last_read_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            CONSTRAINT uq_patient_education_progress_entry UNIQUE (patient_id, education_entry_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_patient_education_progress_patient_id ON patient_education_progress (patient_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_patient_education_progress_education_entry_id ON patient_education_progress (education_entry_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS patient_education_progress")

