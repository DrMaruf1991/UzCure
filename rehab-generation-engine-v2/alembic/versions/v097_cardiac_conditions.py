"""seed_cardiac_conditions

Revision ID: v097_cardiac_conditions
Revises: v096_exercise_id_required
Create Date: 2026-01-31
"""
from alembic import op
import sqlalchemy as sa
from datetime import datetime

# revision identifiers
revision = 'v097_cardiac_conditions'
down_revision = 'v096_exercise_id_required'
branch_labels = None
depends_on = None


def upgrade():
    # Create condition_precautions table if it doesn't exist
    op.execute("""
        CREATE TABLE IF NOT EXISTS condition_precautions (
            id SERIAL PRIMARY KEY,
            condition_code VARCHAR(100) NOT NULL UNIQUE,
            condition_name VARCHAR(200) NOT NULL,
            general_precautions TEXT,
            exercise_guidelines TEXT,
            evidence_source VARCHAR(500),
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS ix_condition_precautions_condition_code ON condition_precautions(condition_code);
    """)
    
    # Seed cardiac condition precautions
    op.execute("""
        INSERT INTO condition_precautions (condition_code, condition_name, general_precautions, exercise_guidelines, evidence_source, created_at)
        VALUES
        ('post_mi_stemi', 'Post-MI (STEMI)', 
         'Monitor for angina, arrhythmias. Avoid Valsalva. Stop if chest pain, dizziness, or excessive fatigue.',
         'Start Phase II 1-2 weeks post-event. Progress based on symptoms and ETT results. RPE 11-14 initially.',
         'AACVPR 2024, AHA/ACC 2024', NOW()),
         
        ('post_mi_nstemi', 'Post-MI (NSTEMI)',
         'Similar to STEMI but may progress faster. Monitor for ischemic symptoms.',
         'Start Phase II when medically stable. Progress based on risk stratification.',
         'AACVPR 2024, AHA/ACC 2024', NOW()),
         
        ('post_cabg', 'Post-CABG Surgery',
         'STERNAL PRECAUTIONS: No pushing, pulling, lifting >2-5kg for 6-8 weeks. Use log roll technique. Pillow splint for cough.',
         'Phase 1: In-hospital mobilization. Phase 2: Weeks 2-12 gradual progression. Upper extremity restrictions until sternal healing.',
         'BACPR 2023, SCAR Trial, STS Guidelines', NOW()),
         
        ('post_valve_surgery', 'Post-Valve Surgery',
         'Sternal precautions if open surgery. Monitor for signs of valve dysfunction. Anticoagulation considerations.',
         'Similar to CABG for open surgery. TAVR patients may progress faster.',
         'AACVPR 2024, ESC 2021', NOW()),
         
        ('heart_failure_hfref', 'Heart Failure (HFrEF)',
         'Monitor for decompensation signs: weight gain, edema, dyspnea at rest. Adjust based on daily status.',
         'Start low intensity. Progress slowly. RPE preferred over HR. Consider interval training.',
         'HF-ACTION Trial, ESC HF Guidelines 2023', NOW()),
         
        ('heart_failure_hfpef', 'Heart Failure (HFpEF)',
         'Often elderly with multiple comorbidities. Monitor BP response. Higher prevalence of chronotropic incompetence.',
         'Similar to HFrEF but may tolerate higher intensities. Focus on functional capacity.',
         'ESC HF Guidelines 2023', NOW()),
         
        ('post_pci', 'Post-PCI (Stent)',
         'Groin precautions if femoral access (24-48h). Monitor for access site complications. Dual antiplatelet therapy.',
         'Can often progress faster than post-MI. Start Phase II within 1-2 weeks.',
         'AACVPR 2024', NOW()),
         
        ('cardiac_transplant', 'Cardiac Transplant',
         'Denervated heart - no angina warning. Blunted HR response. Immunosuppression - infection risk.',
         'Use RPE not HR for intensity. Extended warmup/cooldown. Avoid crowded gyms.',
         'ISHLT Guidelines, AACVPR 2024', NOW()),
         
        ('stable_angina', 'Stable Angina',
         'Exercise below angina threshold. Always have GTN available. Stop if angina occurs.',
         'Titrate to just below angina threshold. May use interval training to accumulate volume.',
         'AACVPR 2024, ESC 2019', NOW()),
         
        ('atrial_fibrillation', 'Atrial Fibrillation',
         'Rate control important before exercise. Monitor for rapid ventricular response. Anticoagulation status.',
         'Use RPE as HR unreliable. May need longer warmup. Avoid extreme intensities.',
         'ESC AF Guidelines 2024', NOW()),
         
        ('peripheral_artery_disease', 'Peripheral Artery Disease (PAD)',
         'Walk to moderate claudication (3-4/5 pain), rest until resolved, repeat. Daily foot inspection.',
         'Gardner protocol: 30-45 min, 3-5x/week. Supervised programs superior to home-based.',
         'AHA PAD Guidelines 2024, Gardner Meta-analysis', NOW()),
         
        ('post_icd', 'Post-ICD Implant',
         'Know ICD settings and shock thresholds. Arm restrictions 4-6 weeks post-implant. Avoid magnetic interference.',
         'Stay 10-20 bpm below shock threshold. Avoid extreme arm movements initially.',
         'AACVPR 2024', NOW()),
         
        ('post_pacemaker', 'Post-Pacemaker',
         'Arm restrictions 4-6 weeks. Avoid magnetic interference. Know rate-response settings.',
         'May have chronotropic incompetence if not rate-responsive. Progress as tolerated.',
         'AACVPR 2024', NOW()),
         
        ('pulmonary_hypertension', 'Pulmonary Hypertension',
         'HIGH RISK. Avoid Valsalva. Stop if syncope, severe dyspnea, or chest pain. Supervised only.',
         'Low to moderate intensity. Progress very slowly. Evidence supports exercise but with caution.',
         'ESC PH Guidelines 2022', NOW()),
         
        ('hypertrophic_cardiomyopathy', 'Hypertrophic Cardiomyopathy',
         'Avoid competitive sports. Monitor for arrhythmias. Stop if syncope or presyncope.',
         'Moderate intensity recreational exercise generally safe. Individualize based on risk.',
         'AHA/ACC HCM Guidelines 2024', NOW()),
         
        ('congenital_heart_disease', 'Congenital Heart Disease (Adult)',
         'Highly variable based on lesion. Know specific anatomy and hemodynamics.',
         'Individualize based on lesion complexity. Many can exercise at moderate-high intensity.',
         'ESC ACHD Guidelines 2020', NOW())
        ON CONFLICT (condition_code) DO UPDATE
        SET condition_name = EXCLUDED.condition_name,
            general_precautions = EXCLUDED.general_precautions,
            exercise_guidelines = EXCLUDED.exercise_guidelines,
            evidence_source = EXCLUDED.evidence_source,
            updated_at = NOW();
    """)


def downgrade():
    op.execute("""
        DELETE FROM condition_precautions
        WHERE condition_code IN (
            'post_mi_stemi', 'post_mi_nstemi', 'post_cabg', 'post_valve_surgery',
            'heart_failure_hfref', 'heart_failure_hfpef', 'post_pci', 'cardiac_transplant',
            'stable_angina', 'atrial_fibrillation', 'peripheral_artery_disease',
            'post_icd', 'post_pacemaker', 'pulmonary_hypertension',
            'hypertrophic_cardiomyopathy', 'congenital_heart_disease'
        );
    """)
