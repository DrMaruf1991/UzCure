"""v814: resync clinics.id sequence to current max(id).

Revision ID: v814_clinics_sequence_resync
Revises: v813_daily_tasks_full_guard
Create Date: 2026-03-24
"""

from alembic import op
import sqlalchemy as sa


revision = "v814_clinics_sequence_resync"
down_revision = "v813_daily_tasks_full_guard"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            DO $$
            DECLARE
                seq_name text;
                max_id bigint;
            BEGIN
                IF to_regclass('public.clinics') IS NULL THEN
                    RETURN;
                END IF;

                SELECT pg_get_serial_sequence('public.clinics', 'id')
                INTO seq_name;

                IF seq_name IS NULL THEN
                    RETURN;
                END IF;

                EXECUTE 'SELECT COALESCE(MAX(id), 1) FROM public.clinics'
                INTO max_id;

                EXECUTE format('SELECT setval(%L, %s, true)', seq_name, max_id);
            END $$;
            """
        )
    )


def downgrade() -> None:
    # Sequence alignment migration; no safe downgrade needed.
    pass

