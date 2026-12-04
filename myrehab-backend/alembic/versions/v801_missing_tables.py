"""Create 11 missing tables + Patient DOB column.

Revision ID: v801_missing_tables
Revises: v800_complete_audit_fixes
Create Date: 2026-03-17
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'v801_missing_tables'
down_revision = 'v800_complete_audit_fixes'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    patient_columns = {col['name'] for col in inspector.get_columns('patients')}
    if 'date_of_birth' not in patient_columns:
        op.add_column('patients', sa.Column('date_of_birth', sa.DateTime(), nullable=True))
    if 'gender_identity' not in patient_columns:
        op.add_column('patients', sa.Column('gender_identity', sa.String(20), nullable=True))

    for tbl, cols in [
        ('diet_rules', [('condition_key', sa.String(50), True), ('diet_type_en', sa.String(200), False),
            ('diet_type_ru', sa.String(200), False), ('diet_type_uz', sa.String(200), False),
            ('caloric_target_en', sa.String(200), False), ('key_principles_en', postgresql.JSON(), False),
            ('restrictions_en', postgresql.JSON(), False), ('hydration', sa.String(200), False),
            ('evidence', sa.String(500), False)]),
        ('supplement_rules', [('condition_key', sa.String(50), True), ('supplements', postgresql.JSON(), False),
            ('disclaimer_en', sa.String(500), False), ('disclaimer_ru', sa.String(500), False),
            ('disclaimer_uz', sa.String(500), False)]),
        ('routing_trigger_rules', [('verdict', sa.String(30), False), ('keyword_patterns', postgresql.JSON(), False),
            ('description', sa.String(300), False)]),
        ('safe_fallback_shells', [('specialty', sa.String(50), False), ('phase', sa.String(30), False),
            ('shell_json', postgresql.JSON(), False)]),
        ('advisory_templates', [('advisory_type', sa.String(50), False), ('condition_pattern', postgresql.JSON(), False),
            ('title_en', sa.String(200), False), ('body_en', sa.Text(), False)]),
        ('comorbidity_priorities', [('condition_icd10', sa.String(10), False), ('priority_rank', sa.Integer(), False),
            ('rationale', sa.String(300), False)]),
        ('condition_data_rules', [('condition_key', sa.String(50), False),
            ('required_fields', postgresql.JSON(), False), ('recommended_fields', postgresql.JSON(), False)]),
        ('condition_system_maps', [('condition_key', sa.String(50), False),
            ('body_system', sa.String(30), False), ('specialty', sa.String(30), False)]),
        ('generation_configs', [('config_key', sa.String(50), True),
            ('config_value', postgresql.JSON(), False), ('description', sa.String(300), False)]),
        ('guideline_versions', [('guideline_name', sa.String(200), False), ('version', sa.String(20), False),
            ('publish_date', sa.Date(), False), ('source_url', sa.String(500), False)]),
        ('non_rehab_icd_patterns', [('icd10_pattern', sa.String(20), False),
            ('description', sa.String(200), False), ('guidance', sa.String(500), False)]),
    ]:
        columns = [sa.Column('id', sa.Integer(), primary_key=True)]
        for name, type_, unique in cols:
            columns.append(sa.Column(name, type_, unique=unique if unique else False, nullable=True))
        columns.append(sa.Column('is_active', sa.Boolean(), default=True))
        columns.append(sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()))
        if not inspector.has_table(tbl):
            op.create_table(tbl, *columns)


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    for tbl in ['non_rehab_icd_patterns', 'guideline_versions', 'generation_configs',
                'condition_system_maps', 'condition_data_rules', 'comorbidity_priorities',
                'advisory_templates', 'safe_fallback_shells', 'routing_trigger_rules',
                'supplement_rules', 'diet_rules']:
        if inspector.has_table(tbl):
            op.drop_table(tbl)

    patient_columns = {col['name'] for col in inspector.get_columns('patients')}
    if 'gender_identity' in patient_columns:
        op.drop_column('patients', 'gender_identity')
    if 'date_of_birth' in patient_columns:
        op.drop_column('patients', 'date_of_birth')