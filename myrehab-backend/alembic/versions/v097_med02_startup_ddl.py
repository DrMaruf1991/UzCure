"""MED-02: Formalize startup DDL in Alembic
Revision ID: v097_med02_startup_ddl
Revises: v096_exercise_id_required
Create Date: 2026-02-25
"""
from alembic import op
revision = "v097_med02_startup_ddl"
down_revision = "v096_exercise_id_required"
branch_labels = None
depends_on = None

def upgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='plan_item_evidence' AND column_name='exercise_id' AND character_maximum_length IS DISTINCT FROM 100) THEN
                ALTER TABLE plan_item_evidence ALTER COLUMN exercise_id TYPE VARCHAR(100);
            END IF;
            IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='adverse_event_feedback' AND column_name='exercise_id' AND character_maximum_length IS DISTINCT FROM 100) THEN
                ALTER TABLE adverse_event_feedback ALTER COLUMN exercise_id TYPE VARCHAR(100);
            END IF;
        END $$;
    """)

def downgrade():
    pass
