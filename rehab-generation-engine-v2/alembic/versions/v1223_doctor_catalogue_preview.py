"""Preserve exact Doctor-admitted catalogue associations and configured segments."""
import sqlalchemy as sa
from alembic import op

revision = 'v1223_doctor_catalogue_preview'
down_revision = 'v1222_doctor_media_url_submissions'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('plan_generation_media') as batch:
        batch.add_column(sa.Column('registry_media_association_id', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('registry_exercise_version', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('registry_media_asset_id', sa.String(36), nullable=True))
        batch.add_column(sa.Column('registry_media_candidate_id', sa.String(64), nullable=True))
        batch.add_column(sa.Column('segment_start_seconds', sa.Numeric(8, 2), nullable=True))
        batch.add_column(sa.Column('segment_end_seconds', sa.Numeric(8, 2), nullable=True))
        batch.add_column(sa.Column('exercise_identity_contract', sa.String(40), nullable=True))
        batch.add_column(sa.Column('preview_master_revision', sa.String(64), nullable=True))
        batch.create_foreign_key('fk_plan_media_catalogue_association', 'exercise_media_associations',
                                 ['registry_media_association_id'], ['id'])
        batch.create_foreign_key('fk_plan_media_catalogue_asset', 'media_assets',
                                 ['registry_media_asset_id'], ['id'])


def downgrade():
    # No downgrade may erase a Doctor's persisted source/segment authority.
    bind = op.get_bind()
    if bind.execute(sa.text('SELECT 1 FROM plan_generation_media WHERE '
        'registry_media_association_id IS NOT NULL OR registry_exercise_version IS NOT NULL OR '
        'registry_media_asset_id IS NOT NULL OR registry_media_candidate_id IS NOT NULL OR '
        'segment_start_seconds IS NOT NULL OR segment_end_seconds IS NOT NULL OR '
        'exercise_identity_contract IS NOT NULL OR preview_master_revision IS NOT NULL LIMIT 1')).first():
        raise RuntimeError('Recorded Doctor catalogue admission history must be preserved')
    with op.batch_alter_table('plan_generation_media') as batch:
        batch.drop_constraint('fk_plan_media_catalogue_asset', type_='foreignkey')
        batch.drop_constraint('fk_plan_media_catalogue_association', type_='foreignkey')
        for name in ('preview_master_revision', 'exercise_identity_contract', 'segment_end_seconds', 'segment_start_seconds', 'registry_media_candidate_id',
                     'registry_media_asset_id', 'registry_exercise_version', 'registry_media_association_id'):
            batch.drop_column(name)
