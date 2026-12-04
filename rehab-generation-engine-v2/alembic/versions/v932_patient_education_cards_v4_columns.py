"""patient_education_cards v4 columns

Revision ID: v932_pat_edu_cards_v4_cols
Revises: v931_users_phone_hash
Create Date: 2026-04-29

Adds v4 fields to patient_education_cards:
- Provenance footer (evidence_source, source_url, was_translated, original_language)
- Content metadata (action_item, emoji_header, related_emoji_sticker, read_time_minutes)
- Safety metadata (icd10_match, retraction_status, firewall_status, slot_label, burden_level)
- Engagement tracking (was_helpful, was_bookmarked, read_duration_seconds)
"""
from alembic import op
import sqlalchemy as sa

revision = 'v932_pat_edu_cards_v4_cols'
down_revision = 'v931_users_phone_hash'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('patient_education_cards', sa.Column('evidence_source', sa.Text(), nullable=True))
    op.add_column('patient_education_cards', sa.Column('source_url', sa.Text(), nullable=True))
    op.add_column('patient_education_cards', sa.Column('was_translated', sa.Boolean(), nullable=True, server_default='false'))
    op.add_column('patient_education_cards', sa.Column('original_language', sa.String(5), nullable=True))
    op.add_column('patient_education_cards', sa.Column('action_item', sa.Text(), nullable=True))
    op.add_column('patient_education_cards', sa.Column('emoji_header', sa.String(10), nullable=True))
    op.add_column('patient_education_cards', sa.Column('related_emoji_sticker', sa.String(20), nullable=True))
    op.add_column('patient_education_cards', sa.Column('read_time_minutes', sa.Integer(), nullable=True))
    op.add_column('patient_education_cards', sa.Column('icd10_match', sa.String(20), nullable=True))
    op.add_column('patient_education_cards', sa.Column('retraction_status', sa.String(30), nullable=True, server_default='CLEAR'))
    op.add_column('patient_education_cards', sa.Column('firewall_status', sa.String(20), nullable=True, server_default='PASSED'))
    op.add_column('patient_education_cards', sa.Column('slot_label', sa.String(30), nullable=True))
    op.add_column('patient_education_cards', sa.Column('burden_level', sa.String(20), nullable=True))
    op.add_column('patient_education_cards', sa.Column('was_helpful', sa.Boolean(), nullable=True))
    op.add_column('patient_education_cards', sa.Column('was_bookmarked', sa.Boolean(), nullable=True, server_default='false'))
    op.add_column('patient_education_cards', sa.Column('read_duration_seconds', sa.Integer(), nullable=True))


def downgrade():
    for col in [
        'evidence_source', 'source_url', 'was_translated', 'original_language',
        'action_item', 'emoji_header', 'related_emoji_sticker', 'read_time_minutes',
        'icd10_match', 'retraction_status', 'firewall_status', 'slot_label',
        'burden_level', 'was_helpful', 'was_bookmarked', 'read_duration_seconds',
    ]:
        op.drop_column('patient_education_cards', col)
