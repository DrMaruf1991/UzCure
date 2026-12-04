"""V614 Comprehensive Plan Generation Fixes

Fixes:
1. rehab_plans column widths — ensure all varchar columns match SQLAlchemy model
2. pharmacogenomic_rules table — missing PGx safety table
3. drug_exercise_interaction_rules seed — clinical drug-exercise safety rules
4. output_language widened from varchar(5) to varchar(10)

Revision ID: v614_plan_gen_fixes
Revises: v613_plan_gen_cache
Create Date: 2026-02-20
"""
from alembic import op
import sqlalchemy as sa

revision = "v614_plan_gen_fixes"
down_revision = "v613_plan_gen_cache"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ========================================================================
    # 1. FIX rehab_plans column widths
    # The SQLAlchemy model defines String(30) etc. but columns may have been
    # created manually with varchar(5). This ensures all columns match model.
    # ========================================================================
    op.execute("""
        DO $$ BEGIN
            -- status: model=String(30), values include 'draft_auto' (10 chars)
            ALTER TABLE rehab_plans ALTER COLUMN status TYPE VARCHAR(30);
        EXCEPTION WHEN undefined_column THEN NULL;
        END $$;
    """)
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE rehab_plans ALTER COLUMN risk_level TYPE VARCHAR(30);
        EXCEPTION WHEN undefined_column THEN NULL;
        END $$;
    """)
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE rehab_plans ALTER COLUMN safety_verdict TYPE VARCHAR(20);
        EXCEPTION WHEN undefined_column THEN NULL;
        END $$;
    """)
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE rehab_plans ALTER COLUMN supervision_level TYPE VARCHAR(30);
        EXCEPTION WHEN undefined_column THEN NULL;
        END $$;
    """)
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE rehab_plans ALTER COLUMN render_mode TYPE VARCHAR(30);
        EXCEPTION WHEN undefined_column THEN NULL;
        END $$;
    """)
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE rehab_plans ALTER COLUMN engine_version TYPE VARCHAR(20);
        EXCEPTION WHEN undefined_column THEN NULL;
        END $$;
    """)
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE rehab_plans ALTER COLUMN diagnosis_stage TYPE VARCHAR(100);
        EXCEPTION WHEN undefined_column THEN NULL;
        END $$;
    """)
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE rehab_plans ALTER COLUMN protocol_status TYPE VARCHAR(20);
        EXCEPTION WHEN undefined_column THEN NULL;
        END $$;
    """)
    op.execute("""
        DO $$ BEGIN
            -- output_language: widened from String(5) to String(10) for locale codes
            ALTER TABLE rehab_plans ALTER COLUMN output_language TYPE VARCHAR(10);
        EXCEPTION WHEN undefined_column THEN NULL;
        END $$;
    """)
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE rehab_plans ALTER COLUMN ai_provider TYPE VARCHAR(50);
        EXCEPTION WHEN undefined_column THEN NULL;
        END $$;
    """)
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE rehab_plans ALTER COLUMN ai_confidence_level TYPE VARCHAR(50);
        EXCEPTION WHEN undefined_column THEN NULL;
        END $$;
    """)
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE rehab_plans ALTER COLUMN delay_reason TYPE VARCHAR(50);
        EXCEPTION WHEN undefined_column THEN NULL;
        END $$;
    """)
    op.execute("""
        DO $$ BEGIN
            ALTER TABLE rehab_plans ALTER COLUMN pause_reason TYPE VARCHAR(50);
        EXCEPTION WHEN undefined_column THEN NULL;
        END $$;
    """)

    # ========================================================================
    # 2. CREATE pharmacogenomic_rules table
    # Drug Safety Oracle queries this for PGx interactions (CYP2D6, CYP2C19, etc.)
    # Without it, PGx checks silently fail and return 0 interactions.
    # ========================================================================
    op.execute("""
        CREATE TABLE IF NOT EXISTS pharmacogenomic_rules (
            id SERIAL PRIMARY KEY,
            gene VARCHAR(50) NOT NULL,
            gene_variant VARCHAR(100),
            drug_atc_code VARCHAR(10),
            drug_name VARCHAR(100) NOT NULL,
            risk_level VARCHAR(20) NOT NULL DEFAULT 'moderate',
            interaction_type VARCHAR(50),
            clinical_consequence TEXT,
            recommendation_if_known TEXT,
            recommendation_if_unknown TEXT,
            exercise_impact TEXT,
            dose_adjustment TEXT,
            alternative_drugs TEXT,
            cpic_guideline_id VARCHAR(50),
            evidence_source TEXT,
            evidence_tier VARCHAR(10) DEFAULT 'B',
            populations_at_risk TEXT,
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)
    # Index for fast lookups
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_pgx_drug_atc ON pharmacogenomic_rules(drug_atc_code)
            WHERE is_active = TRUE
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_pgx_gene ON pharmacogenomic_rules(gene)
            WHERE is_active = TRUE
    """)

    # ========================================================================
    # 3. SEED pharmacogenomic_rules with common PGx interactions
    # Source: CPIC guidelines (cpicpgx.org), PharmGKB
    # ========================================================================
    op.execute("""
        INSERT INTO pharmacogenomic_rules
            (gene, gene_variant, drug_atc_code, drug_name, risk_level,
             interaction_type, clinical_consequence, recommendation_if_known,
             recommendation_if_unknown, exercise_impact, evidence_source, evidence_tier)
        VALUES
            -- CYP2D6 + Metoprolol (beta-blocker)
            ('CYP2D6', 'poor_metabolizer', 'C07AB02', 'metoprolol', 'high',
             'pharmacokinetic', 'Poor metabolizers have 5x higher plasma levels → excessive bradycardia, hypotension',
             'Reduce dose 50-75% or switch to atenolol (not CYP2D6 dependent). RPE-based exercise monitoring mandatory.',
             'Use RPE-based exercise monitoring instead of HR targets. Watch for excessive bradycardia during exercise.',
             'Blunted HR response amplified in poor metabolizers → RPE is only reliable intensity guide. Max RPE 13.',
             'CPIC 2019 Beta-blocker Guideline; PharmGKB', 'A'),

            -- CYP2D6 + Duloxetine (SNRI)
            ('CYP2D6', 'poor_metabolizer', 'N06AX21', 'duloxetine', 'moderate',
             'pharmacokinetic', 'Poor metabolizers have higher duloxetine levels → increased sedation, dizziness',
             'Monitor for excessive sedation. Consider dose reduction.',
             'Monitor for dizziness during balance exercises and position changes.',
             'Increased sedation/dizziness risk during balance and coordination exercises. Supervise fall-risk exercises.',
             'CPIC; PharmGKB', 'B'),

            -- CYP2C19 + Clopidogrel
            ('CYP2C19', 'poor_metabolizer', 'B01AC04', 'clopidogrel', 'high',
             'pharmacokinetic', 'Poor metabolizers cannot activate clopidogrel → no antiplatelet effect',
             'Switch to prasugrel or ticagrelor per CPIC guidelines.',
             'Standard bleeding precautions during exercise. Avoid high-impact/contact activities.',
             'If on clopidogrel without PGx testing, assume standard bleeding risk. Avoid high-impact exercise.',
             'CPIC 2022 Clopidogrel Guideline', 'A'),

            -- CYP2C9/VKORC1 + Warfarin
            ('CYP2C9', 'poor_metabolizer', 'B01AA03', 'warfarin', 'high',
             'pharmacokinetic', 'Poor metabolizers need 20-50% lower warfarin dose → increased bleeding risk',
             'Use pharmacogenomic dosing algorithm. More frequent INR monitoring.',
             'Avoid contact sports and high-fall-risk exercises. Monitor for bruising.',
             'High bleeding risk during exercise. No contact/high-impact. Supervised balance exercises only.',
             'CPIC 2017 Warfarin Guideline', 'A'),

            -- HLA-B*5801 + Allopurinol
            ('HLA-B', '*5801', 'M04AA01', 'allopurinol', 'critical',
             'hypersensitivity', 'HLA-B*5801 carriers: 80-97x increased risk of severe cutaneous adverse reactions (SCAR)',
             'Contraindicated. Use febuxostat or probenecid instead.',
             'Standard exercise prescription. If patient develops skin rash, stop exercise and seek medical attention.',
             'No direct exercise impact, but SCAR risk requires medication awareness.',
             'CPIC 2016 Allopurinol Guideline; ACR 2020', 'A')
        ON CONFLICT DO NOTHING
    """)

    # ========================================================================
    # 4. SEED drug_exercise_interaction_rules (if table exists but empty)
    # These are the critical drug-exercise interactions that the Drug Safety
    # Oracle should flag for poly-pharmacy patients.
    # Source: ACSM Guidelines 11th Ed Table 6.3, ESC Position Statements
    # ========================================================================
    op.execute("""
        CREATE TABLE IF NOT EXISTS drug_exercise_interaction_rules (
            id SERIAL PRIMARY KEY,
            drug_class VARCHAR(100),
            drug_atc_pattern VARCHAR(20),
            drug_name_pattern VARCHAR(100),
            interaction_type VARCHAR(50) NOT NULL,
            severity VARCHAR(20) NOT NULL DEFAULT 'moderate',
            exercise_impact TEXT NOT NULL,
            hr_monitoring_note TEXT,
            bp_monitoring_note TEXT,
            contraindicated_exercises TEXT,
            recommended_modifications TEXT,
            max_rpe_override INTEGER,
            evidence_source TEXT,
            evidence_tier VARCHAR(10) DEFAULT 'B',
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_dei_drug_class ON drug_exercise_interaction_rules(drug_class)
            WHERE is_active = TRUE
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS idx_dei_atc ON drug_exercise_interaction_rules(drug_atc_pattern)
            WHERE is_active = TRUE
    """)
    op.execute("""
        INSERT INTO drug_exercise_interaction_rules
            (drug_class, drug_atc_pattern, drug_name_pattern, interaction_type, severity,
             exercise_impact, hr_monitoring_note, bp_monitoring_note,
             contraindicated_exercises, recommended_modifications, max_rpe_override,
             evidence_source, evidence_tier)
        VALUES
            -- Beta-blockers
            ('beta_blocker', 'C07%', '%metoprolol%|%atenolol%|%bisoprolol%|%propranolol%|%carvedilol%',
             'hr_blunting', 'high',
             'Beta-blockers blunt exercise heart rate response. HR-based targets are UNRELIABLE.',
             'DO NOT use HR zones for intensity. Use RPE (Borg 6-20) as PRIMARY intensity guide. '
             'Peak HR reduced by 20-30 bpm. Chronotropic incompetence expected.',
             'Orthostatic hypotension risk during position changes. Allow 10-sec transition between positions.',
             NULL,
             'RPE-based monitoring mandatory (RPE 11-13 for moderate intensity). '
             'Extended warm-up (10 min). Gradual cool-down (10 min). Avoid sudden stops.',
             13,
             'ACSM Guidelines 11th Ed Ch.6 Table 6.3; ESC 2020', 'A'),

            -- ACE Inhibitors
            ('ace_inhibitor', 'C09A%', '%lisinopril%|%enalapril%|%ramipril%|%perindopril%',
             'hypotension', 'moderate',
             'ACE inhibitors cause vasodilation → orthostatic hypotension risk during exercise.',
             NULL,
             'Monitor BP before exercise. Delay exercise if SBP < 90 or > 180 mmHg. '
             'Watch for dizziness during position changes (supine → standing).',
             NULL,
             'Avoid rapid position changes. Extend warm-up. Ensure hydration. '
             'Monitor for first-dose hypotension if newly prescribed.',
             NULL,
             'ACSM Guidelines 11th Ed; AHA 2019', 'A'),

            -- SGLT2 Inhibitors
            ('sglt2_inhibitor', 'A10BK%', '%empagliflozin%|%dapagliflozin%|%canagliflozin%',
             'dehydration_hypotension', 'moderate',
             'SGLT2 inhibitors cause osmotic diuresis → dehydration and hypotension risk during exercise.',
             NULL,
             'Monitor for orthostatic symptoms. Ensure adequate hydration before/during/after exercise.',
             'High-intensity interval training in heat',
             'Ensure 500ml water intake before exercise. Monitor volume status. '
             'Exercise in cool environments when possible. Shorten sessions in heat.',
             NULL,
             'ADA 2024; ACSM Guidelines 11th Ed', 'B'),

            -- Metformin
            ('biguanide', 'A10BA%', '%metformin%',
             'hypoglycemia_risk', 'moderate',
             'Metformin + prolonged exercise (>45 min) → hypoglycemia risk, especially with concurrent insulin/SU.',
             NULL, NULL,
             'Prolonged exercise >60 min without carbohydrate supplementation',
             'Carry fast-acting glucose. Monitor BG before exercise (delay if <100 mg/dL). '
             'Carbohydrate snack before sessions >45 min. Avoid exercise during peak drug effect.',
             NULL,
             'ADA Standards of Care 2024; ACSM/ADA Joint Position Statement', 'A'),

            -- Gabapentinoids
            ('gabapentinoid', 'N03AX%', '%gabapentin%|%pregabalin%',
             'cns_sedation', 'moderate',
             'Gabapentinoids cause sedation, dizziness, and impaired coordination → fall risk during balance exercises.',
             NULL, NULL,
             'Unsupervised balance exercises on unstable surfaces',
             'Supervised balance training only. Use parallel bars/wall support. '
             'Schedule exercise before medication peak (avoid 2-3h post-dose). '
             'Start with seated exercises, progress to standing with support.',
             NULL,
             'ACSM Guidelines 11th Ed; Falls Prevention CPG 2022', 'B'),

            -- SNRIs (Duloxetine)
            ('snri', 'N06AX%', '%duloxetine%|%venlafaxine%|%desvenlafaxine%',
             'cns_sedation', 'low',
             'SNRIs may cause dizziness, drowsiness, and blood pressure changes during exercise.',
             NULL,
             'Monitor BP response. SNRIs may increase BP in some patients.',
             NULL,
             'Gradual position changes. Monitor for excessive sedation during first 2 weeks of therapy.',
             NULL,
             'ACSM Guidelines 11th Ed', 'B'),

            -- Anticoagulants
            ('anticoagulant', 'B01A%', '%warfarin%|%rivaroxaban%|%apixaban%|%dabigatran%|%enoxaparin%|%aspirin%',
             'bleeding_risk', 'moderate',
             'Anticoagulants increase bleeding risk during contact/high-impact exercise.',
             NULL, NULL,
             'Contact sports. High-impact plyometrics. Activities with high fall risk.',
             'Avoid contact activities and high-impact exercise. '
             'Use low-impact alternatives (cycling, swimming, walking). '
             'Check INR/PT before exercise if on warfarin. Report unusual bruising.',
             NULL,
             'ACSM Guidelines 11th Ed; ASH 2020', 'A'),

            -- Statins
            ('statin', 'C10AA%', '%atorvastatin%|%rosuvastatin%|%simvastatin%|%pravastatin%',
             'myopathy_risk', 'low',
             'Statins may cause myalgia/myopathy. Exercise-induced CK elevation may be additive.',
             NULL, NULL, NULL,
             'Monitor for unusual muscle pain, weakness, or dark urine. '
             'CK levels may be elevated post-exercise (expected). '
             'If myalgia develops, reduce exercise intensity and consult prescriber.',
             NULL,
             'AHA 2019 Statin Safety; ACSM Guidelines 11th Ed', 'B'),

            -- Diuretics
            ('diuretic', 'C03%', '%hydrochlorothiazide%|%furosemide%|%spironolactone%|%chlorthalidone%',
             'electrolyte_dehydration', 'moderate',
             'Diuretics cause fluid/electrolyte loss → dehydration, hypokalemia, cramping risk during exercise.',
             NULL,
             'Monitor for orthostatic hypotension. Check BP before exercise.',
             'Prolonged exercise in hot environments',
             'Ensure adequate hydration and electrolyte intake. '
             'Avoid exercising in heat. Monitor for muscle cramps, weakness, or arrhythmia signs.',
             NULL,
             'ACSM Guidelines 11th Ed; AHA 2019', 'A'),

            -- Insulin
            ('insulin', 'A10A%', '%insulin%',
             'hypoglycemia_risk', 'high',
             'Insulin + exercise → significant hypoglycemia risk. MANDATORY glucose monitoring.',
             NULL, NULL,
             'Exercise during peak insulin action without glucose monitoring',
             'Check BG before, during (if >30 min), and after exercise. '
             'Target pre-exercise BG 100-250 mg/dL. '
             'Carry 15-20g fast-acting glucose. '
             'Reduce insulin dose 20-50% on exercise days (per prescriber). '
             'Avoid injection site that will be exercised.',
             NULL,
             'ADA Standards of Care 2024; ACSM/ADA Joint Position Statement 2010', 'A')

        ON CONFLICT DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS drug_exercise_interaction_rules")
    op.execute("DROP TABLE IF EXISTS pharmacogenomic_rules")
    # Column width changes are safe to leave (wider is always compatible)
