"""
v6.1b: Add dosage_ranges + equipment_materials to exercise_library.
dosage_ranges: Fortress V3 uses THIS (not LLM output) for dose envelope.
equipment_materials: Allergy matching (latex bands, etc).

Revision ID: v610b_exercise_library_enhance
Revises: v610_evidence_architecture
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy import inspect

revision = 'v610b_exercise_library_enhance'
down_revision = 'v610_evidence_architecture'
branch_labels = None
depends_on = None


def _col_exists(table, column):
    bind = op.get_bind()
    insp = inspect(bind)
    cols = [c['name'] for c in insp.get_columns(table)]
    return column in cols


def upgrade():
    if not _col_exists('exercise_library', 'dosage_ranges'):
        op.add_column('exercise_library', sa.Column('dosage_ranges', sa.JSON(), nullable=True,
            comment='{"sets_min":1,"sets_max":4,"reps_min":5,"reps_max":20,"hold_min":0,"hold_max":30}'))

    if not _col_exists('exercise_library', 'equipment_materials'):
        op.add_column('exercise_library', sa.Column('equipment_materials', ARRAY(sa.String()), nullable=True,
            comment='["latex","resistance_band","theraband"] for allergy matching'))

    if not _col_exists('exercise_library', 'exercise_tags'):
        op.add_column('exercise_library', sa.Column('exercise_tags', ARRAY(sa.String()), nullable=True,
            comment='["high_impact","balance","cardio","isometric"] for drug-exercise exclusion matching'))


def downgrade():
    if _col_exists('exercise_library', 'dosage_ranges'):
        op.drop_column('exercise_library', 'dosage_ranges')
    if _col_exists('exercise_library', 'equipment_materials'):
        op.drop_column('exercise_library', 'equipment_materials')
    if _col_exists('exercise_library', 'exercise_tags'):
        op.drop_column('exercise_library', 'exercise_tags')
