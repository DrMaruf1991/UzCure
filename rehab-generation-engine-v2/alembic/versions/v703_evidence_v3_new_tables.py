"""v3.0 Evidence Layer: New tables + column upgrades.

Revision ID: v703_evidence_v3_new_tables
Revises: v702_evidence_v3_columns
Create Date: 2026-02-28
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = 'v703_evidence_v3_new_tables'
down_revision = 'v702_evidence_v3_columns'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'mesh_mapping_cache',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('icd10_code', sa.String(10), nullable=False, index=True),
        sa.Column('icd10_description', sa.String(255), nullable=False),
        sa.Column('mesh_descriptor_id', sa.String(20), nullable=False),
        sa.Column('mesh_term', sa.String(255), nullable=False),
        sa.Column('mesh_tree_numbers', sa.Text(), nullable=True),
        sa.Column('mesh_scope_note', sa.Text(), nullable=True),
        sa.Column('mapping_source', sa.String(30), nullable=False, server_default='umls'),
        sa.Column('mapping_confidence', sa.String(10), nullable=False, server_default='HIGH'),
        sa.Column('is_exact_match', sa.Boolean(), server_default='true'),
        sa.Column('umls_cui', sa.String(15), nullable=True),
        sa.Column('pubmed_query_term', sa.String(255), nullable=False),
        sa.Column('include_subheadings', sa.Text(), nullable=True),
        sa.Column('exclude_subheadings', sa.Text(), nullable=True),
        sa.Column('rehab_specialty', sa.String(50), nullable=True),
        sa.Column('is_rehab_relevant', sa.Boolean(), server_default='true'),
        sa.Column('version', sa.Integer(), server_default='1'),
        sa.Column('verified_by', sa.String(100), nullable=True),
        sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index('ix_mesh_mapping_icd10_mesh', 'mesh_mapping_cache',
                     ['icd10_code', 'mesh_descriptor_id'], unique=True)
    op.create_index('ix_mesh_mapping_specialty', 'mesh_mapping_cache', ['rehab_specialty'])

    op.create_table(
        'drug_nutrition_rules',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('atc_code', sa.String(10), nullable=False, index=True),
        sa.Column('atc_description', sa.String(100), nullable=False),
        sa.Column('drug_example', sa.String(100), nullable=True),
        sa.Column('nutrient', sa.String(100), nullable=False, index=True),
        sa.Column('nutrient_category', sa.String(50), nullable=True),
        sa.Column('interaction_type', sa.String(30), nullable=False),
        sa.Column('severity', sa.String(10), nullable=False),
        sa.Column('mechanism', sa.Text(), nullable=False),
        sa.Column('clinical_significance', sa.Text(), nullable=False),
        sa.Column('rehab_relevance', sa.Text(), nullable=True),
        sa.Column('exercise_impact', sa.Text(), nullable=True),
        sa.Column('monitoring_required', sa.Text(), nullable=True),
        sa.Column('dietary_guidance_en', sa.Text(), nullable=False),
        sa.Column('dietary_guidance_ru', sa.Text(), nullable=True),
        sa.Column('dietary_guidance_uz', sa.Text(), nullable=True),
        sa.Column('evidence_source', sa.Text(), nullable=False),
        sa.Column('evidence_level', sa.String(1), server_default='B'),
        sa.Column('last_reviewed', sa.DateTime(timezone=True), nullable=True),
        sa.Column('is_active', sa.Boolean(), server_default='true'),
        sa.Column('requires_monitoring', sa.Boolean(), server_default='false'),
        sa.Column('version', sa.Integer(), server_default='1'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index('ix_drug_nutrition_atc_nutrient', 'drug_nutrition_rules',
                     ['atc_code', 'nutrient'], unique=True)
    op.create_index('ix_drug_nutrition_severity', 'drug_nutrition_rules', ['severity'])

    op.create_table(
        'contradiction_rules',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('exercise_a_pattern', sa.String(100), nullable=False),
        sa.Column('exercise_b_pattern', sa.String(100), nullable=False),
        sa.Column('match_type', sa.String(20), nullable=False, server_default='tag'),
        sa.Column('contradiction_type', sa.String(30), nullable=False),
        sa.Column('severity', sa.String(10), nullable=False),
        sa.Column('rationale', sa.Text(), nullable=False),
        sa.Column('risk_description', sa.Text(), nullable=False),
        sa.Column('resolution_strategy', sa.String(30), nullable=False, server_default='remove_one'),
        sa.Column('preferred_exercise', sa.String(10), nullable=True),
        sa.Column('separation_hours', sa.Integer(), nullable=True),
        sa.Column('applies_to_specialties', sa.Text(), nullable=True),
        sa.Column('applies_to_phases', sa.Text(), nullable=True),
        sa.Column('condition_context', sa.String(100), nullable=True),
        sa.Column('evidence_source', sa.Text(), nullable=False),
        sa.Column('evidence_level', sa.String(1), server_default='B'),
        sa.Column('is_active', sa.Boolean(), server_default='true'),
        sa.Column('version', sa.Integer(), server_default='1'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index('ix_contradiction_pair', 'contradiction_rules',
                     ['exercise_a_pattern', 'exercise_b_pattern'], unique=True)
    op.create_index('ix_contradiction_severity', 'contradiction_rules', ['severity'])

    op.add_column('evidence_cache', sa.Column('query_string', sa.Text(), nullable=True))
    op.add_column('evidence_cache', sa.Column('filters_applied', sa.JSON(), nullable=True))
    op.add_column('evidence_cache', sa.Column('service_version', sa.String(10), nullable=True))
    op.add_column('evidence_cache', sa.Column('grading_method', sa.String(30), nullable=True))
    op.add_column('evidence_cache', sa.Column('population_filter', sa.JSON(), nullable=True))
    op.add_column('evidence_cache', sa.Column('decay_flags', sa.JSON(), nullable=True))

    op.add_column('guideline_chunks',
        sa.Column('decay_status', sa.String(15), nullable=True, server_default='current'))
    op.add_column('guideline_chunks', sa.Column('source_pub_year', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('guideline_chunks', 'source_pub_year')
    op.drop_column('guideline_chunks', 'decay_status')
    op.drop_column('evidence_cache', 'decay_flags')
    op.drop_column('evidence_cache', 'population_filter')
    op.drop_column('evidence_cache', 'grading_method')
    op.drop_column('evidence_cache', 'service_version')
    op.drop_column('evidence_cache', 'filters_applied')
    op.drop_column('evidence_cache', 'query_string')
    op.drop_index('ix_contradiction_severity', 'contradiction_rules')
    op.drop_index('ix_contradiction_pair', 'contradiction_rules')
    op.drop_table('contradiction_rules')
    op.drop_index('ix_drug_nutrition_severity', 'drug_nutrition_rules')
    op.drop_index('ix_drug_nutrition_atc_nutrient', 'drug_nutrition_rules')
    op.drop_table('drug_nutrition_rules')
    op.drop_index('ix_mesh_mapping_specialty', 'mesh_mapping_cache')
    op.drop_index('ix_mesh_mapping_icd10_mesh', 'mesh_mapping_cache')
    op.drop_table('mesh_mapping_cache')
