"""Phase 2.5: Zero-hardcoding — 7 tables replacing 21K lines of hardcoded data.

Revision ID: v103_zero_hardcoding
Revises: v102_phase2_infrastructure
Create Date: 2026-02-09
"""
from alembic import op
import sqlalchemy as sa

revision = 'v103_zero_hardcoding'
down_revision = 'v102_phase2_infrastructure'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. exercise_library
    op.execute("""
        CREATE TABLE IF NOT EXISTS exercise_library (
            id SERIAL PRIMARY KEY,
            exercise_id VARCHAR(100) UNIQUE NOT NULL,
            canonical_name VARCHAR(300) NOT NULL,
            display_name JSONB,
            aliases JSONB,
            specialty VARCHAR(50) NOT NULL,
            body_system VARCHAR(50),
            body_region VARCHAR(50),
            category VARCHAR(100),
            subcategory VARCHAR(100),
            allowed_phases JSONB,
            applicable_conditions JSONB,
            contraindications JSONB,
            precautions JSONB,
            evidence_level VARCHAR(10),
            evidence_source VARCHAR(500),
            safety_level VARCHAR(20),
            default_sets VARCHAR(50),
            default_reps VARCHAR(50),
            default_hold VARCHAR(50),
            default_frequency VARCHAR(100),
            progression_criteria TEXT,
            video_url VARCHAR(500),
            thumbnail_url VARCHAR(500),
            equipment_needed JSONB,
            supervision_level VARCHAR(50),
            source_registry VARCHAR(50),
            quality_score FLOAT DEFAULT 100.0,
            times_used INTEGER DEFAULT 0,
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_exercise_library_exercise_id ON exercise_library (exercise_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_exercise_library_specialty ON exercise_library (specialty)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_exercise_library_body_region ON exercise_library (body_region)")

    # 2. clinical_guidelines
    op.execute("""
        CREATE TABLE IF NOT EXISTS clinical_guidelines (
            id SERIAL PRIMARY KEY,
            code VARCHAR(100) UNIQUE NOT NULL,
            name VARCHAR(300) NOT NULL,
            organization VARCHAR(200) NOT NULL,
            category VARCHAR(100) NOT NULL,
            parameters JSONB NOT NULL,
            applicable_conditions JSONB,
            applicable_populations JSONB,
            source_reference VARCHAR(500),
            year_published INTEGER,
            evidence_level VARCHAR(10),
            is_active BOOLEAN DEFAULT TRUE,
            version VARCHAR(20) DEFAULT '1.0',
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_clinical_guidelines_code ON clinical_guidelines (code)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_clinical_guidelines_org ON clinical_guidelines (organization)")

    # 3. medication_rules
    op.execute("""
        CREATE TABLE IF NOT EXISTS medication_rules (
            id SERIAL PRIMARY KEY,
            drug_name VARCHAR(100) NOT NULL,
            drug_class VARCHAR(100) NOT NULL,
            constraints JSONB NOT NULL,
            exercise_flags JSONB,
            is_active BOOLEAN DEFAULT TRUE,
            source VARCHAR(300),
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_medication_rules_drug ON medication_rules (drug_name)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_medication_rules_class ON medication_rules (drug_class)")

    # 4. safety_rules
    op.execute("""
        CREATE TABLE IF NOT EXISTS safety_rules (
            id SERIAL PRIMARY KEY,
            rule_code VARCHAR(100) UNIQUE NOT NULL,
            name VARCHAR(200) NOT NULL,
            triggers JSONB NOT NULL,
            verdict VARCHAR(20) NOT NULL,
            severity VARCHAR(20) NOT NULL,
            escalation TEXT NOT NULL,
            source VARCHAR(300),
            version VARCHAR(20) DEFAULT '1.0.0',
            is_active BOOLEAN DEFAULT TRUE,
            can_be_removed BOOLEAN DEFAULT FALSE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_safety_rules_code ON safety_rules (rule_code)")

    # 5. evidence_societies
    op.execute("""
        CREATE TABLE IF NOT EXISTS evidence_societies (
            id SERIAL PRIMARY KEY,
            code VARCHAR(50) UNIQUE NOT NULL,
            full_name VARCHAR(300) NOT NULL,
            category VARCHAR(100),
            website_url VARCHAR(500),
            applicable_specialties JSONB,
            is_whitelisted BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_evidence_societies_code ON evidence_societies (code)")

    # 6. exercise_cache
    op.execute("""
        CREATE TABLE IF NOT EXISTS exercise_cache (
            id SERIAL PRIMARY KEY,
            exercise_id VARCHAR(100) UNIQUE NOT NULL,
            canonical_name VARCHAR(300) NOT NULL,
            display_name JSONB,
            specialty VARCHAR(50),
            body_region VARCHAR(50),
            icd11_codes JSONB,
            citing_societies JSONB,
            evidence_source TEXT,
            quality_score FLOAT DEFAULT 50.0,
            times_used INTEGER DEFAULT 0,
            times_approved INTEGER DEFAULT 0,
            times_rejected INTEGER DEFAULT 0,
            exercise_data JSONB,
            status VARCHAR(20) DEFAULT 'pending',
            promoted_to_library BOOLEAN DEFAULT FALSE,
            approved_by INTEGER,
            generated_by_provider VARCHAR(50),
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_exercise_cache_id ON exercise_cache (exercise_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_exercise_cache_status ON exercise_cache (status)")

    # 7. condition_society_map
    op.execute("""
        CREATE TABLE IF NOT EXISTS condition_society_map (
            id SERIAL PRIMARY KEY,
            condition_code VARCHAR(100) NOT NULL,
            society_code VARCHAR(50) NOT NULL,
            is_primary BOOLEAN DEFAULT FALSE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_csm_condition ON condition_society_map (condition_code)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_csm_society ON condition_society_map (society_code)")


def downgrade() -> None:
    for t in ['condition_society_map', 'exercise_cache', 'evidence_societies',
              'safety_rules', 'medication_rules', 'clinical_guidelines', 'exercise_library']:
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
