"""
Add applicable_conditions support for exercises

Revision ID: v094
Revises: v093_indexes_constraints
Create Date: 2026-01-26

This migration adds:
1. applicable_conditions column to plan_exercises (JSON array)
2. exercise_conditions lookup table for condition-based queries
3. Indexes for efficient condition-based filtering
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, ARRAY

# revision identifiers
revision = 'v094_applicable_conditions'
down_revision = 'neuro_registry_001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # =========================================================================
    # 1. Add applicable_conditions column to plan_exercises
    # =========================================================================
    op.add_column(
        'plan_exercises',
        sa.Column('applicable_conditions', JSONB, nullable=True, 
                  comment='JSON array of conditions this exercise applies to')
    )
    
    op.add_column(
        'plan_exercises',
        sa.Column('evidence_source', sa.String(500), nullable=True,
                  comment='Evidence source reference (e.g., "MDS 2018, AHA/ASA 2016")')
    )
    
    op.add_column(
        'plan_exercises',
        sa.Column('evidence_level', sa.String(10), nullable=True,
                  comment='Evidence level (A, B, C, D)')
    )
    
    op.add_column(
        'plan_exercises',
        sa.Column('safety_level', sa.String(20), nullable=True,
                  comment='Safety level (very_low, low, moderate, high)')
    )
    
    op.add_column(
        'plan_exercises',
        sa.Column('body_system', sa.String(50), nullable=True,
                  comment='Body system category from registry')
    )
    
    op.add_column(
        'plan_exercises',
        sa.Column('body_region', sa.String(50), nullable=True,
                  comment='Body region from registry')
    )

    # =========================================================================
    # 2. Create exercise_conditions lookup table
    # =========================================================================
    op.create_table(
        'exercise_conditions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('exercise_id', sa.String(100), nullable=False, index=True,
                  comment='Canonical exercise ID from registry'),
        sa.Column('condition_code', sa.String(100), nullable=False, index=True,
                  comment='Condition code (e.g., stroke_ischemic, parkinson)'),
        sa.Column('condition_name', sa.String(200), nullable=True,
                  comment='Human-readable condition name'),
        sa.Column('is_primary', sa.Boolean(), default=False,
                  comment='True if this is a primary indication'),
        sa.Column('evidence_level', sa.String(10), nullable=True,
                  comment='Evidence level for this specific condition'),
        sa.Column('precautions', sa.Text(), nullable=True,
                  comment='Condition-specific precautions'),
        sa.Column('contraindicated', sa.Boolean(), default=False,
                  comment='True if contraindicated for this condition'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint('exercise_id', 'condition_code', name='uq_exercise_condition')
    )
    
    # =========================================================================
    # 3. Create condition_precautions reference table
    # =========================================================================
    op.create_table(
        'condition_precautions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('condition_code', sa.String(100), nullable=False, unique=True, index=True),
        sa.Column('condition_name', sa.String(200), nullable=False),
        sa.Column('general_precautions', sa.Text(), nullable=True,
                  comment='General precautions for this condition'),
        sa.Column('absolute_contraindications', JSONB, nullable=True,
                  comment='JSON array of absolute contraindications'),
        sa.Column('relative_contraindications', JSONB, nullable=True,
                  comment='JSON array of relative contraindications'),
        sa.Column('exercise_guidelines', sa.Text(), nullable=True,
                  comment='General exercise guidelines for condition'),
        sa.Column('evidence_source', sa.String(500), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now())
    )

    # =========================================================================
    # 4. Create indexes for efficient queries
    # =========================================================================
    
    # GIN index for JSONB applicable_conditions (for @> containment queries)
    op.execute('''
        CREATE INDEX IF NOT EXISTS ix_plan_exercises_applicable_conditions 
        ON plan_exercises USING GIN (applicable_conditions)
    ''')
    
    # Composite index for condition-based exercise lookups
    op.create_index(
        'ix_exercise_conditions_lookup',
        'exercise_conditions',
        ['condition_code', 'exercise_id', 'is_primary']
    )
    
    # Index for evidence level filtering
    op.create_index(
        'ix_plan_exercises_evidence',
        'plan_exercises',
        ['evidence_level', 'safety_level']
    )

    # =========================================================================
    # 5. Seed condition_precautions with key neurological conditions
    # =========================================================================
    op.execute('''
        INSERT INTO condition_precautions (condition_code, condition_name, general_precautions, evidence_source) VALUES
        ('stroke_ischemic', 'Ischemic Stroke', 'Monitor BP during exercise. Avoid Valsalva. Watch for fatigue.', 'AHA/ASA 2016'),
        ('stroke_hemorrhagic', 'Hemorrhagic Stroke', 'Stricter BP control. Delayed exercise initiation. Neurosurgery clearance.', 'AHA/ASA 2016'),
        ('parkinson', 'Parkinson Disease', 'Exercise during ON medication periods. Fall prevention. Amplitude focus.', 'MDS 2018'),
        ('multiple_sclerosis', 'Multiple Sclerosis', 'Heat sensitivity (Uhthoff). Cool environment <22 degrees C. NO hot yoga. Water <85 degrees F.', 'CMSC/NMSS 2020'),
        ('tbi', 'Traumatic Brain Injury', 'Sub-symptom threshold. Stop if symptoms increase >2 points. Cognitive rest.', 'Amsterdam 2023'),
        ('concussion', 'Concussion', 'Graded return to activity. 24h symptom-free before progression.', 'Amsterdam 2023'),
        ('sci_complete', 'Complete SCI', 'Monitor for autonomic dysreflexia (T6+). Thermoregulation. Skin protection.', 'ISCoS 2017'),
        ('sci_incomplete', 'Incomplete SCI', 'Activity-based therapy. Preserve/restore function. AD monitoring.', 'ISCoS 2017'),
        ('als', 'ALS/MND', 'NEVER exercise to exhaustion. 50-70% HRmax only. Stop if fatigue >12-24h.', 'AAN 2009'),
        ('gbs', 'Guillain-Barr  Syndrome', 'NEVER to exhaustion. If fatigue >12-24h, reduce intensity by 20%.', 'GBS/CIDP Foundation 2014'),
        ('cidp', 'CIDP', 'Similar to GBS. Monitor for relapse. Fatigue management critical.', 'GBS/CIDP Foundation 2014'),
        ('vestibular_neuritis', 'Vestibular Neuritis', 'Habituation exercises. Progress based on symptoms. VOR training.', 'APTA/ANPT 2022'),
        ('bppv', 'BPPV', 'Canalith repositioning maneuvers. Identify affected canal. High success rate.', 'APTA/ANPT 2022'),
        ('cerebellar_ataxia', 'Cerebellar Ataxia', 'Avoid overexertion - worsens coordination temporarily. High repetition training.', 'Cochrane 2014'),
        ('diabetic_neuropathy', 'Diabetic Peripheral Neuropathy', 'Foot inspection before/after. Weight-bearing IS safe (ADA 2025). Protective footwear.', 'ADA Standards 2025'),
        ('dementia', 'Dementia', 'Simple instructions. Constant supervision. Familiar routines. Caregiver involvement.', 'Cochrane 2015'),
        ('huntington', 'Huntington Disease', 'Fall prevention. Stationary equipment preferred. Monitor chorea.', 'EHDN Guidelines'),
        ('cerebral_palsy', 'Cerebral Palsy', 'PRT does NOT increase spasticity. Modify for GMFCS level. Functional focus.', 'Verschuren 2016')
        ON CONFLICT (condition_code) DO NOTHING
    ''')


def downgrade() -> None:
    # Drop indexes
    op.execute('DROP INDEX IF EXISTS ix_plan_exercises_applicable_conditions')
    op.drop_index('ix_exercise_conditions_lookup', table_name='exercise_conditions')
    op.drop_index('ix_plan_exercises_evidence', table_name='plan_exercises')
    
    # Drop tables
    op.drop_table('condition_precautions')
    op.drop_table('exercise_conditions')
    
    # Remove columns from plan_exercises
    op.drop_column('plan_exercises', 'body_region')
    op.drop_column('plan_exercises', 'body_system')
    op.drop_column('plan_exercises', 'safety_level')
    op.drop_column('plan_exercises', 'evidence_level')
    op.drop_column('plan_exercises', 'evidence_source')
    op.drop_column('plan_exercises', 'applicable_conditions')

