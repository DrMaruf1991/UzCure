"""cme_events multilingual name and description

Revision ID: v933_cme_events_multilingual
Revises: v932_pat_edu_cards_v4_cols
Create Date: 2026-04-29
"""
from alembic import op
import sqlalchemy as sa

revision = 'v933_cme_events_multilingual'
down_revision = 'v932_pat_edu_cards_v4_cols'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('cme_events', sa.Column('name_ru', sa.String(300), nullable=True))
    op.add_column('cme_events', sa.Column('name_uz', sa.String(300), nullable=True))
    op.add_column('cme_events', sa.Column('description_ru', sa.Text(), nullable=True))
    op.add_column('cme_events', sa.Column('description_uz', sa.Text(), nullable=True))


def downgrade():
    op.drop_column('cme_events', 'description_uz')
    op.drop_column('cme_events', 'description_ru')
    op.drop_column('cme_events', 'name_uz')
    op.drop_column('cme_events', 'name_ru')
