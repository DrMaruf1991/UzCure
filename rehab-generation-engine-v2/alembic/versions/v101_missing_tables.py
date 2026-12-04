"""H-01 FIX: Create 19 tables that exist in models but have no migration.

Revision ID: v101_missing_tables
Revises: v100_nurse_visits
Create Date: 2026-02-09
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = 'v101_missing_tables'
down_revision = ('v100_nurse_visits', 'add_fk_indexes')
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create 19 missing tables. Uses IF NOT EXISTS so it's safe to run
    even if some tables were created manually."""

    # 1. ai_consents
    op.execute("""
        CREATE TABLE IF NOT EXISTS ai_consents (
            id SERIAL PRIMARY KEY,
            patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
            consent_type VARCHAR(100) NOT NULL,
            consented BOOLEAN NOT NULL DEFAULT FALSE,
            consented_at TIMESTAMP WITH TIME ZONE,
            withdrawn_at TIMESTAMP WITH TIME ZONE,
            ip_address VARCHAR(45),
            user_agent TEXT,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 2. alerts
    op.execute("""
        CREATE TABLE IF NOT EXISTS alerts (
            id SERIAL PRIMARY KEY,
            patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
            doctor_id INTEGER REFERENCES users(id),
            alert_type VARCHAR(50) NOT NULL,
            message TEXT NOT NULL,
            severity VARCHAR(20) DEFAULT 'medium',
            is_read BOOLEAN DEFAULT FALSE,
            read_at TIMESTAMP WITH TIME ZONE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 3. caregiver_links
    op.execute("""
        CREATE TABLE IF NOT EXISTS caregiver_links (
            id SERIAL PRIMARY KEY,
            patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
            caregiver_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            relationship VARCHAR(100),
            access_level VARCHAR(50) DEFAULT 'view',
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 4. caregiver_alerts
    op.execute("""
        CREATE TABLE IF NOT EXISTS caregiver_alerts (
            id SERIAL PRIMARY KEY,
            caregiver_link_id INTEGER NOT NULL REFERENCES caregiver_links(id) ON DELETE CASCADE,
            alert_type VARCHAR(50) NOT NULL,
            message TEXT NOT NULL,
            is_read BOOLEAN DEFAULT FALSE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 5. compliance_logs
    op.execute("""
        CREATE TABLE IF NOT EXISTS compliance_logs (
            id SERIAL PRIMARY KEY,
            patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
            plan_id INTEGER REFERENCES rehab_plans(id) ON DELETE SET NULL,
            date DATE NOT NULL,
            tasks_total INTEGER DEFAULT 0,
            tasks_completed INTEGER DEFAULT 0,
            compliance_rate FLOAT DEFAULT 0.0,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 6. condition_precautions
    op.execute("""
        CREATE TABLE IF NOT EXISTS condition_precautions (
            id SERIAL PRIMARY KEY,
            condition_key VARCHAR(100) NOT NULL,
            precaution_type VARCHAR(50) NOT NULL,
            description TEXT NOT NULL,
            severity VARCHAR(20) DEFAULT 'medium',
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 7. daily_tasks
    op.execute("""
        CREATE TABLE IF NOT EXISTS daily_tasks (
            id SERIAL PRIMARY KEY,
            patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
            plan_id INTEGER NOT NULL REFERENCES rehab_plans(id) ON DELETE CASCADE,
            plan_exercise_id INTEGER NOT NULL REFERENCES plan_exercises(id) ON DELETE CASCADE,
            scheduled_date DATE NOT NULL,
            exercise_name VARCHAR(200) NOT NULL,
            exercise_description TEXT,
            prescribed_sets INTEGER DEFAULT 3,
            prescribed_reps INTEGER DEFAULT 10,
            prescribed_hold_seconds INTEGER,
            prescribed_duration_minutes INTEGER,
            exercise_video_url VARCHAR(500),
            exercise_thumbnail_url VARCHAR(500),
            video_source VARCHAR(200),
            video_evidence_level VARCHAR(20),
            stop_if_pain_exceeds INTEGER DEFAULT 7,
            precautions TEXT,
            contraindications TEXT,
            status VARCHAR(20) DEFAULT 'pending',
            is_completed BOOLEAN DEFAULT FALSE,
            completed_at TIMESTAMP WITH TIME ZONE,
            started_at TIMESTAMP WITH TIME ZONE,
            actual_sets INTEGER,
            actual_reps INTEGER,
            actual_hold_seconds INTEGER,
            actual_duration_minutes INTEGER,
            pain_before INTEGER,
            pain_after INTEGER,
            fatigue_level INTEGER,
            patient_notes TEXT,
            skipped_reason TEXT,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 8. doctor_patient
    op.execute("""
        CREATE TABLE IF NOT EXISTS doctor_patient (
            id SERIAL PRIMARY KEY,
            patient_id INTEGER NOT NULL REFERENCES patients(id),
            doctor_id INTEGER NOT NULL REFERENCES users(id),
            role VARCHAR(50) DEFAULT 'specialist',
            status VARCHAR(20) DEFAULT 'active',
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 9. outcome_assessments
    op.execute("""
        CREATE TABLE IF NOT EXISTS outcome_assessments (
            id SERIAL PRIMARY KEY,
            patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
            plan_id INTEGER REFERENCES rehab_plans(id) ON DELETE SET NULL,
            assessment_type VARCHAR(50) NOT NULL,
            assessment_tool VARCHAR(100),
            score_value FLOAT NOT NULL,
            score_max FLOAT,
            score_unit VARCHAR(50),
            body_region VARCHAR(50),
            notes TEXT,
            assessed_by INTEGER REFERENCES users(id),
            assessed_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 10. patient_medications
    op.execute("""
        CREATE TABLE IF NOT EXISTS patient_medications (
            id SERIAL PRIMARY KEY,
            patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
            medication_name VARCHAR(200) NOT NULL,
            dosage VARCHAR(100),
            frequency VARCHAR(100),
            route VARCHAR(50),
            start_date DATE,
            end_date DATE,
            is_active BOOLEAN DEFAULT TRUE,
            prescribing_doctor VARCHAR(200),
            notes TEXT,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 11. plan_exercises
    op.execute("""
        CREATE TABLE IF NOT EXISTS plan_exercises (
            id SERIAL PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES rehab_plans(id) ON DELETE CASCADE,
            exercise_name VARCHAR(200) NOT NULL,
            exercise_id VARCHAR(100) NOT NULL,
            exercise_description TEXT,
            target_area VARCHAR(100),
            video_url VARCHAR(500),
            thumbnail_url VARCHAR(500),
            video_source VARCHAR(200),
            video_evidence_level VARCHAR(20),
            exercise_video_id INTEGER REFERENCES exercise_videos(id),
            applicable_conditions JSONB,
            evidence_source VARCHAR(500),
            evidence_level VARCHAR(10),
            safety_level VARCHAR(20),
            body_system VARCHAR(50),
            body_region VARCHAR(50),
            sets INTEGER DEFAULT 3,
            reps INTEGER DEFAULT 10,
            hold_seconds INTEGER,
            duration_minutes INTEGER,
            frequency_per_week INTEGER DEFAULT 3,
            phase_number INTEGER DEFAULT 1,
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 12. plan_visibility_rules
    op.execute("""
        CREATE TABLE IF NOT EXISTS plan_visibility_rules (
            id SERIAL PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES rehab_plans(id) ON DELETE CASCADE,
            max_visible_phase INTEGER DEFAULT 1,
            unlock_mode VARCHAR(20) DEFAULT 'manual',
            auto_progress_enabled BOOLEAN DEFAULT FALSE,
            updated_by INTEGER REFERENCES users(id),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 13. progress_snapshots
    op.execute("""
        CREATE TABLE IF NOT EXISTS progress_snapshots (
            id SERIAL PRIMARY KEY,
            patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
            plan_id INTEGER REFERENCES rehab_plans(id) ON DELETE SET NULL,
            snapshot_date DATE NOT NULL,
            pain_score FLOAT,
            mobility_score FLOAT,
            strength_score FLOAT,
            function_score FLOAT,
            overall_progress FLOAT,
            notes TEXT,
            created_by INTEGER REFERENCES users(id),
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 14. rehab_phases
    op.execute("""
        CREATE TABLE IF NOT EXISTS rehab_phases (
            id SERIAL PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES rehab_plans(id) ON DELETE CASCADE,
            phase_number INTEGER NOT NULL,
            phase_name VARCHAR(100) NOT NULL,
            clinical_goals TEXT,
            entry_criteria TEXT,
            exit_criteria TEXT,
            regression_criteria TEXT,
            expected_duration_days INTEGER,
            min_duration_days INTEGER,
            max_duration_days INTEGER,
            allowed_interventions TEXT,
            prohibited_interventions TEXT,
            max_pain_threshold INTEGER DEFAULT 5,
            max_load_percentage FLOAT DEFAULT 100.0,
            is_current BOOLEAN DEFAULT FALSE,
            started_at TIMESTAMP WITH TIME ZONE,
            completed_at TIMESTAMP WITH TIME ZONE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 15. teleconsult_sessions
    op.execute("""
        CREATE TABLE IF NOT EXISTS teleconsult_sessions (
            id SERIAL PRIMARY KEY,
            patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
            doctor_id INTEGER NOT NULL REFERENCES users(id),
            scheduled_at TIMESTAMP WITH TIME ZONE,
            started_at TIMESTAMP WITH TIME ZONE,
            ended_at TIMESTAMP WITH TIME ZONE,
            status VARCHAR(20) DEFAULT 'scheduled',
            session_type VARCHAR(50) DEFAULT 'video',
            notes TEXT,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 16. teleconsult_reminders
    op.execute("""
        CREATE TABLE IF NOT EXISTS teleconsult_reminders (
            id SERIAL PRIMARY KEY,
            session_id INTEGER NOT NULL REFERENCES teleconsult_sessions(id) ON DELETE CASCADE,
            remind_at TIMESTAMP WITH TIME ZONE NOT NULL,
            sent BOOLEAN DEFAULT FALSE,
            sent_at TIMESTAMP WITH TIME ZONE,
            channel VARCHAR(20) DEFAULT 'push',
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 17. teleconsult_availability
    op.execute("""
        CREATE TABLE IF NOT EXISTS teleconsult_availability (
            id SERIAL PRIMARY KEY,
            doctor_id INTEGER NOT NULL REFERENCES users(id),
            day_of_week INTEGER NOT NULL,
            start_time TIME NOT NULL,
            end_time TIME NOT NULL,
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)

    # 18. user_sessions
    op.execute("""
        CREATE TABLE IF NOT EXISTS user_sessions (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            token_hash VARCHAR(256),
            device_info TEXT,
            ip_address VARCHAR(45),
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            expires_at TIMESTAMP WITH TIME ZONE,
            revoked_at TIMESTAMP WITH TIME ZONE
        )
    """)

    # Create indexes for performance
    op.execute("CREATE INDEX IF NOT EXISTS ix_daily_tasks_patient_date ON daily_tasks (patient_id, scheduled_date)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_daily_tasks_plan_id ON daily_tasks (plan_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_plan_exercises_plan_id ON plan_exercises (plan_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_plan_exercises_exercise_id ON plan_exercises (exercise_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_rehab_phases_plan_id ON rehab_phases (plan_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_alerts_patient_id ON alerts (patient_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_compliance_logs_patient_date ON compliance_logs (patient_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_doctor_patient_both ON doctor_patient (doctor_id, patient_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_outcome_assessments_patient ON outcome_assessments (patient_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_teleconsult_sessions_patient ON teleconsult_sessions (patient_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_user_sessions_user_id ON user_sessions (user_id)")


def downgrade() -> None:
    """Drop what this revision creates, in reverse dependency order.

    Every CREATE here is IF NOT EXISTS. On a database built from this chain,
    plan_exercises, rehab_phases, daily_tasks, doctor_patient, ai_consents and
    condition_precautions come from earlier revisions (v050/v051/548d987cc461 ...)
    whose own downgrades drop them, so dropping them here (CASCADE) took their
    indexes too and 548d987cc461's downgrade then stopped `alembic downgrade base`
    on ix_plan_exercises_exercise_id (E5). The tables and indexes below are the
    ones this revision adds to such a database (measured on PostgreSQL 16,
    2026-10-05).
    """
    for index in ("ix_daily_tasks_patient_date", "ix_doctor_patient_both", "ix_rehab_phases_plan_id"):
        op.execute(f"DROP INDEX IF EXISTS {index}")
    tables = [
        "teleconsult_reminders", "teleconsult_availability", "teleconsult_sessions",
        "user_sessions", "progress_snapshots", "plan_visibility_rules",
        "compliance_logs", "caregiver_alerts", "caregiver_links",
        "outcome_assessments", "patient_medications", "alerts",
    ]
    for t in tables:
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
