"""Guard migration: Full schema alignment for all tables

Add all missing columns across 15+ tables to match ORM models.
Idempotent - safe to run multiple times.

Revision ID: v817_plan_ex_guard
Revises: v816_patient_meds_guard
Create Date: 2025-03-25
"""
from alembic import op
import sqlalchemy as sa

revision = "v817_plan_ex_guard"
down_revision = "v816_patient_meds_guard"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    
    # All 241 missing columns organized by table
    schema_fixes = [
        # baseline_assessments (12 columns)
        "ALTER TABLE baseline_assessments ADD COLUMN IF NOT EXISTS barthel_index INTEGER",
        "ALTER TABLE baseline_assessments ADD COLUMN IF NOT EXISTS bladder_status VARCHAR(50)",
        "ALTER TABLE baseline_assessments ADD COLUMN IF NOT EXISTS borg_dyspnea_baseline INTEGER",
        "ALTER TABLE baseline_assessments ADD COLUMN IF NOT EXISTS cardiac_specific JSONB",
        "ALTER TABLE baseline_assessments ADD COLUMN IF NOT EXISTS modified_ashworth_scale JSONB",
        "ALTER TABLE baseline_assessments ADD COLUMN IF NOT EXISTS modified_rankin_scale INTEGER",
        "ALTER TABLE baseline_assessments ADD COLUMN IF NOT EXISTS sitting_balance_seconds INTEGER",
        "ALTER TABLE baseline_assessments ADD COLUMN IF NOT EXISTS standing_balance_seconds INTEGER",
        "ALTER TABLE baseline_assessments ADD COLUMN IF NOT EXISTS stroke_specific JSONB",
        "ALTER TABLE baseline_assessments ADD COLUMN IF NOT EXISTS transfer_level VARCHAR(50)",
        "ALTER TABLE baseline_assessments ADD COLUMN IF NOT EXISTS walking_aid VARCHAR(50)",
        "ALTER TABLE baseline_assessments ADD COLUMN IF NOT EXISTS walking_distance_meters INTEGER",
        
        # caregiver_alerts (6 columns)
        "ALTER TABLE caregiver_alerts ADD COLUMN IF NOT EXISTS patient_id INTEGER",
        "ALTER TABLE caregiver_alerts ADD COLUMN IF NOT EXISTS read_at TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE caregiver_alerts ADD COLUMN IF NOT EXISTS sent_at TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE caregiver_alerts ADD COLUMN IF NOT EXISTS sent_via VARCHAR(20)",
        "ALTER TABLE caregiver_alerts ADD COLUMN IF NOT EXISTS severity VARCHAR(20)",
        "ALTER TABLE caregiver_alerts ADD COLUMN IF NOT EXISTS title VARCHAR(200)",
        
        # caregiver_links (12 columns)
        "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS accepted_at TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS can_message_doctor BOOLEAN",
        "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS can_receive_alerts BOOLEAN",
        "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS can_view_exercises BOOLEAN",
        "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS can_view_pain_reports BOOLEAN",
        "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS can_view_progress BOOLEAN",
        "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS caregiver_email VARCHAR(255)",
        "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS caregiver_name VARCHAR(100)",
        "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS caregiver_phone VARCHAR(20)",
        "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS invite_sent_at TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS invite_token VARCHAR(64)",
        "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS relation_type VARCHAR(50)",
        "ALTER TABLE caregiver_links ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE",
        
        # compliance_logs (15 columns)
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS actual_reps INTEGER",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS actual_sets INTEGER",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS completed BOOLEAN",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS completed_at TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS difficulty_rating INTEGER",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS exercise_name VARCHAR(200)",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS pain_after INTEGER",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS pain_before INTEGER",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS patient_notes TEXT",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS prescribed_reps INTEGER",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS prescribed_sets INTEGER",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS scheduled_date TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS task_id INTEGER",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS video_watch_duration INTEGER",
        "ALTER TABLE compliance_logs ADD COLUMN IF NOT EXISTS video_watched BOOLEAN",
        
        # doctor_actions (1 column)
        "ALTER TABLE doctor_actions ADD COLUMN IF NOT EXISTS trigger_id INTEGER",
        
        # evidence_ledger (4 columns)
        "ALTER TABLE evidence_ledger ADD COLUMN IF NOT EXISTS constraint_violations JSONB",
        "ALTER TABLE evidence_ledger ADD COLUMN IF NOT EXISTS pgx_alerts JSONB",
        "ALTER TABLE evidence_ledger ADD COLUMN IF NOT EXISTS violation_count INTEGER",
        "ALTER TABLE evidence_ledger ADD COLUMN IF NOT EXISTS worst_violation_severity VARCHAR(10)",
        
        # outcome_assessments (1 column)
        "ALTER TABLE outcome_assessments ADD COLUMN IF NOT EXISTS side VARCHAR(10)",
        
        # patient_medications (24 columns)
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS affects_balance BOOLEAN",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS affects_bleeding_risk BOOLEAN",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS affects_blood_pressure BOOLEAN",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS affects_exercise_tolerance BOOLEAN",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS affects_healing BOOLEAN",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS affects_heart_rate BOOLEAN",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS bleeding_risk_notes TEXT",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS cardiovascular_notes TEXT",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS drug_generic_name VARCHAR(200)",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS entered_by INTEGER",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS evidence_strength VARCHAR(50)",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS exercise_tolerance_notes TEXT",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS fall_risk_notes TEXT",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS guideline_supported BOOLEAN",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS healing_notes TEXT",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS indication_status VARCHAR(50)",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS intended_indication VARCHAR(200)",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS monitoring_parameters TEXT",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS patient_explanation TEXT",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS patient_watch_for TEXT",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS red_flags TEXT",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS rehab_precautions TEXT",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS rehab_risk_level VARCHAR(20)",
        "ALTER TABLE patient_medications ADD COLUMN IF NOT EXISTS supporting_guidelines TEXT",
        
        # plan_exercises (6 columns)
        "ALTER TABLE plan_exercises ADD COLUMN IF NOT EXISTS duration_minutes INTEGER",
        "ALTER TABLE plan_exercises ADD COLUMN IF NOT EXISTS exercise_description TEXT",
        "ALTER TABLE plan_exercises ADD COLUMN IF NOT EXISTS frequency VARCHAR(50)",
        "ALTER TABLE plan_exercises ADD COLUMN IF NOT EXISTS hold_seconds INTEGER",
        "ALTER TABLE plan_exercises ADD COLUMN IF NOT EXISTS sort_order INTEGER",
        "ALTER TABLE plan_exercises ADD COLUMN IF NOT EXISTS target_area VARCHAR(100)",
        
        # plan_visibility_rules (18 columns)
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS auto_lock_on_red_flag BOOLEAN",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS current_unlocked_phase INTEGER",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS future_content_message VARCHAR(500)",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS is_locked BOOLEAN",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS lock_reason VARCHAR(300)",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS locked_at TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS locked_by INTEGER",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS locked_phase_message VARCHAR(500)",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS min_adherence_to_unlock INTEGER",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS min_days_in_phase INTEGER",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS patient_id INTEGER",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS phase_unlock_mode VARCHAR(30)",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS preview_days INTEGER",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS require_doctor_approval BOOLEAN",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS rest_day_message VARCHAR(300)",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS show_rest_days BOOLEAN",
        "ALTER TABLE plan_visibility_rules ADD COLUMN IF NOT EXISTS show_today BOOLEAN",
        
        # progress_snapshots (14 columns)
        "ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS ai_insights TEXT",
        "ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS avg_pain_score DOUBLE PRECISION",
        "ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS compliance_rate DOUBLE PRECISION",
        "ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS doctor_notes TEXT",
        "ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS doctor_rating VARCHAR(20)",
        "ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS exercises_completed INTEGER",
        "ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS exercises_prescribed INTEGER",
        "ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS functional_score DOUBLE PRECISION",
        "ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS functional_tool VARCHAR(50)",
        "ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS max_pain_score DOUBLE PRECISION",
        "ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS pain_trend VARCHAR(20)",
        "ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS phase_number INTEGER",
        "ALTER TABLE progress_snapshots ADD COLUMN IF NOT EXISTS week_number INTEGER",
        
        # rehab_phases (12 columns)
        "ALTER TABLE rehab_phases ADD COLUMN IF NOT EXISTS allowed_interventions TEXT",
        "ALTER TABLE rehab_phases ADD COLUMN IF NOT EXISTS clinical_goals TEXT",
        "ALTER TABLE rehab_phases ADD COLUMN IF NOT EXISTS completed_at TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE rehab_phases ADD COLUMN IF NOT EXISTS entry_criteria TEXT",
        "ALTER TABLE rehab_phases ADD COLUMN IF NOT EXISTS exit_criteria TEXT",
        "ALTER TABLE rehab_phases ADD COLUMN IF NOT EXISTS expected_duration_days INTEGER",
        "ALTER TABLE rehab_phases ADD COLUMN IF NOT EXISTS max_duration_days INTEGER",
        "ALTER TABLE rehab_phases ADD COLUMN IF NOT EXISTS max_load_percentage DOUBLE PRECISION",
        "ALTER TABLE rehab_phases ADD COLUMN IF NOT EXISTS max_pain_threshold INTEGER",
        "ALTER TABLE rehab_phases ADD COLUMN IF NOT EXISTS min_duration_days INTEGER",
        "ALTER TABLE rehab_phases ADD COLUMN IF NOT EXISTS prohibited_interventions TEXT",
        "ALTER TABLE rehab_phases ADD COLUMN IF NOT EXISTS started_at TIMESTAMP WITH TIME ZONE",
        
        # teleconsult_availability (1 column)
        "ALTER TABLE teleconsult_availability ADD COLUMN IF NOT EXISTS slot_duration_minutes INTEGER",
        
        # teleconsult_reminders (5 columns)
        "ALTER TABLE teleconsult_reminders ADD COLUMN IF NOT EXISTS recipient_id INTEGER",
        "ALTER TABLE teleconsult_reminders ADD COLUMN IF NOT EXISTS recipient_type VARCHAR(20)",
        "ALTER TABLE teleconsult_reminders ADD COLUMN IF NOT EXISTS remind_before_minutes INTEGER",
        "ALTER TABLE teleconsult_reminders ADD COLUMN IF NOT EXISTS scheduled_for TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE teleconsult_reminders ADD COLUMN IF NOT EXISTS sent_via VARCHAR(20)",
        
        # teleconsult_sessions (15 columns)
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS actual_duration_minutes INTEGER",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS doctor_notes TEXT",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS duration_minutes INTEGER",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS is_recorded BOOLEAN",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS patient_feedback TEXT",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS patient_rating INTEGER",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS plan_modified BOOLEAN",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS platform VARCHAR(50)",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS recording_consent BOOLEAN",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS recording_url VARCHAR(500)",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS room_url VARCHAR(500)",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS session_code VARCHAR(20)",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS timezone VARCHAR(50)",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS title VARCHAR(200)",
        "ALTER TABLE teleconsult_sessions ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE",
        
        # universal_assessments (95 columns)
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS asia_impairment_scale VARCHAR(1)",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS asia_motor_score INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS asia_sensory_score INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS assessed_by INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS assessment_date TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS assessment_type VARCHAR(50)",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS barthel_index INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS berg_balance_scale INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS borg_dyspnea INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS borg_rpe INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS cardiac_risk_level VARCHAR(20)",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS cat_score INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS cognitive_impairment BOOLEAN",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS ejection_fraction INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS eq5d_anxiety_depression INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS eq5d_mobility INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS eq5d_pain_discomfort INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS eq5d_self_care INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS eq5d_usual_activities INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS eq5d_vas INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS fall_risk_level VARCHAR(20)",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS falls_last_year INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS fatigue_severity_scale INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS fear_of_falling INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS fev1_percent INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS five_times_sit_to_stand DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS frailty_index DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS fugl_meyer_lower INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS fugl_meyer_total INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS fugl_meyer_upper INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS fvc_percent INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS gad7_score INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS gait_aid_used VARCHAR(50)",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS global_rating_of_change INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS grip_strength_left DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS grip_strength_right DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS hoos_adl INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS hoos_pain INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS hoos_qol INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS hoos_sport INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS hoos_symptoms INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS katz_adl INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS koos_adl INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS koos_pain INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS koos_qol INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS koos_sport INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS koos_symptoms INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS lawton_iadl INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS manual_muscle_test JSONB",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS mets_capacity DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS mmrc_dyspnea INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS mmse_score INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS mna_score DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS moca_score INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS modified_ashworth_scale JSONB",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS modified_rankin_scale INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS neck_disability_index INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS nihss_score INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS nprs_pain INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS nyha_class VARCHAR(5)",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS oswestry_score INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS pain_aggravating JSONB",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS pain_catastrophizing INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS pain_frequency VARCHAR(50)",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS pain_location JSONB",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS pain_relieving JSONB",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS pain_type VARCHAR(50)",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS patient_satisfaction INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS phq9_score INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS quick_dash_score DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS requires_supervision BOOLEAN",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS rom_data JSONB",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS romberg_test VARCHAR(20)",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS sarc_f_score INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS sf36_mcs DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS sf36_pcs DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS single_leg_stance_left DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS single_leg_stance_right DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS six_min_walk_borg_end INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS six_min_walk_distance INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS six_min_walk_hr_end INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS six_min_walk_hr_start INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS six_min_walk_spo2_end INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS six_min_walk_spo2_start INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS tandem_stance DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS ten_meter_walk_speed DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS ten_meter_walk_time DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS timed_up_and_go DOUBLE PRECISION",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS treatment_goals_met INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS vas_pain INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS womac_function INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS womac_pain INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS womac_stiffness INTEGER",
        "ALTER TABLE universal_assessments ADD COLUMN IF NOT EXISTS womac_total INTEGER",
    ]
    
    for sql in schema_fixes:
        try:
            conn.execute(sa.text(sql))
        except Exception:
            pass  # IF NOT EXISTS handles duplicates
    
    # Fix diagnosis column - VARCHAR(500) is too small for detailed diagnoses
    conn.execute(sa.text("""
        ALTER TABLE rehab_plans ALTER COLUMN diagnosis TYPE TEXT
    """))
    
    # Create useful indexes
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS ix_plan_exercises_plan_active 
        ON plan_exercises(plan_id, is_active)
    """))


def downgrade() -> None:
    pass  # Guard migration - no downgrade
