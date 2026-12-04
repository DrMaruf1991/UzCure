"""
Add orthopedic conditions to condition_precautions

Revision ID: v095
Revises: v094_applicable_conditions
Create Date: 2026-01-28

This migration adds orthopedic condition precautions:
- ACL reconstruction
- Total knee arthroplasty (TKA)
- Total hip arthroplasty (THA) - posterior and anterior approaches
- Rotator cuff repair
- Knee osteoarthritis
- Hip osteoarthritis
- Rheumatoid arthritis
- Ankle fracture
- Meniscus repair
- Lumbar disc herniation
- Spinal stenosis
- Distal radius fracture
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers
revision = 'v095_orthopedic_conditions'
down_revision = 'v094_applicable_conditions'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # =========================================================================
    # Seed condition_precautions with orthopedic conditions
    # =========================================================================
    op.execute('''
        INSERT INTO condition_precautions (condition_code, condition_name, general_precautions, evidence_source) VALUES
        
        -- Knee Conditions
        ('acl_reconstruction', 'ACL Reconstruction', 
         'Phase-based progression critical. Protect graft 0-6 weeks. No open chain knee extension 0-90  early. Quad activation priority. RTS criteria: LSI >90% on hop tests.', 
         'JOSPT ACL 2012, MOON Group 2015'),
        
        ('total_knee_arthroplasty', 'Total Knee Arthroplasty (TKA)', 
         'ROM goals: 0  extension, 120  flexion by 12 weeks. DVT prophylaxis. Weight bearing as tolerated usually. Avoid high impact long-term.', 
         'APTA TKA CPG 2020, AAOS TKA 2022'),
        
        ('meniscus_repair', 'Meniscus Repair', 
         'Protect repair 6 weeks. Limited flexion early (surgeon-specific). Avoid deep squats 12 weeks. Different from meniscectomy protocol.', 
         'JOSPT Meniscus 2018'),
        
        ('knee_osteoarthritis', 'Knee Osteoarthritis', 
         'Quadriceps strengthening is first-line treatment (Level A). Aerobic exercise recommended. Aquatic therapy if land-based not tolerated.', 
         'AAOS OA 2021, EULAR OA 2023, ACR/AF 2019'),
        
        ('patellofemoral_syndrome', 'Patellofemoral Pain Syndrome', 
         'Hip and quad strengthening. Avoid aggravating activities initially. Patellar taping may help. Address biomechanics.', 
         'JOSPT PFPS 2019'),
        
        -- Hip Conditions
        ('total_hip_arthroplasty_posterior', 'THA - Posterior Approach', 
         'Hip precautions: No flexion >90 , no adduction past midline, no internal rotation. Precautions typically 6-12 weeks.', 
         'AAOS THA 2023'),
        
        ('total_hip_arthroplasty_anterior', 'THA - Anterior Approach', 
         'Avoid hip extension and external rotation early. May have fewer restrictions. Surgeon-specific protocols vary.', 
         'AAOS THA 2023'),
        
        ('hip_fracture', 'Hip Fracture', 
         'Weight bearing per surgeon (WBAT vs partial). Fall prevention critical. Osteoporosis workup. High mortality risk - mobilize early.', 
         'AAOS Hip Fracture 2021'),
        
        ('hip_osteoarthritis', 'Hip Osteoarthritis', 
         'Strengthening and aerobic exercise recommended. Aquatic therapy effective. Tai Chi conditionally recommended.', 
         'AAOS Hip OA 2023, EULAR OA 2023'),
        
        -- Shoulder Conditions
        ('rotator_cuff_repair', 'Rotator Cuff Repair', 
         'Immobilization 4-6 weeks. PROM before AROM. Protect repair - no active motion early. Return to strength 12-16 weeks.', 
         'AAOS Rotator Cuff 2019, AAOS RCR 2025'),
        
        ('frozen_shoulder', 'Adhesive Capsulitis (Frozen Shoulder)', 
         'Gentle ROM within pain tolerance. Avoid aggressive stretching in inflammatory phase. May take 12-24 months to resolve.', 
         'AAOS Frozen Shoulder 2023'),
        
        ('shoulder_instability', 'Shoulder Instability', 
         'Protect from at-risk positions. Strengthen rotator cuff and scapular stabilizers. Sport-specific rehab for athletes.', 
         'AAOS Shoulder Instability 2020'),
        
        -- Spine Conditions
        ('lumbar_disc_herniation', 'Lumbar Disc Herniation', 
         'Directional preference assessment (McKenzie). Extension often beneficial. Avoid prolonged flexion. Core stabilization.', 
         'APTA LBP CPG, McKenzie Method'),
        
        ('lumbar_fusion', 'Lumbar Spinal Fusion', 
         'Protect fusion site. No BLT (bending, lifting, twisting) 6-12 weeks. Gradual return to activity. Log roll for bed mobility.', 
         'NASS Guidelines'),
        
        ('spinal_stenosis', 'Lumbar Spinal Stenosis', 
         'Flexion-biased exercises (shopping cart sign). Avoid extension. Aquatic therapy helpful. Stationary bike well-tolerated.', 
         'APTA LBP CPG'),
        
        -- Ankle/Foot Conditions
        ('ankle_fracture', 'Ankle Fracture', 
         'Weight bearing per surgeon and fixation stability. Early ROM when stable. Edema management. Progress to proprioception.', 
         'JOSPT Ankle Guidelines'),
        
        ('ankle_sprain', 'Lateral Ankle Sprain', 
         'PRICE initially. Early mobilization better than immobilization. Balance training critical for prevention. Brace for return to sport.', 
         'JOSPT Ankle 2021'),
        
        ('achilles_tendinopathy', 'Achilles Tendinopathy', 
         'Eccentric loading is first-line treatment. Avoid complete rest. Gradual load progression. May take 3-6 months.', 
         'JOSPT Achilles 2018'),
        
        ('achilles_repair', 'Achilles Tendon Repair', 
         'Protect repair 12 weeks. No active plantarflexion early. No dorsiflexion beyond neutral 6-12 weeks. Gradual calf strengthening.', 
         'AAOS Achilles 2023'),
        
        ('plantar_fasciitis', 'Plantar Fasciitis', 
         'Stretching (calf and plantar fascia). Intrinsic foot strengthening. Orthotics may help. Avoid barefoot on hard surfaces.', 
         'APTA Foot Guidelines'),
        
        -- Wrist/Hand/Elbow Conditions
        ('distal_radius_fracture', 'Distal Radius Fracture', 
         'Early mobilization when stable improves outcomes. Edema control. Restore grip strength. Monitor for CRPS signs.', 
         'JOSPT DRF 2024, AAOS DRF 2020'),
        
        ('carpal_tunnel_syndrome', 'Carpal Tunnel Syndrome', 
         'Nerve gliding exercises. Wrist splinting at night. Ergonomic modifications. Surgery if conservative fails.', 
         'AAOS CTS 2024'),
        
        ('lateral_epicondylitis', 'Lateral Epicondylitis (Tennis Elbow)', 
         'Eccentric wrist extensor exercises effective. Counterforce brace may help. Activity modification. Often self-limiting.', 
         'JOSPT Tennis Elbow CPG'),
        
        -- Arthritis Conditions
        ('rheumatoid_arthritis', 'Rheumatoid Arthritis', 
         'Low-impact aerobic exercise strongly recommended. Strengthening safe and effective. Reduce intensity during flares. Monitor joint protection.', 
         'ACR RA Exercise 2022'),
        
        ('hand_osteoarthritis', 'Hand Osteoarthritis', 
         'ROM exercises strongly recommended by EULAR. Grip strengthening. Joint protection education. Splinting for thumb CMC.', 
         'EULAR Hand OA 2018')
        
        ON CONFLICT (condition_code) DO UPDATE SET
            general_precautions = EXCLUDED.general_precautions,
            evidence_source = EXCLUDED.evidence_source
    ''')


def downgrade() -> None:
    # Remove orthopedic conditions
    op.execute('''
        DELETE FROM condition_precautions WHERE condition_code IN (
            'acl_reconstruction', 'total_knee_arthroplasty', 'meniscus_repair',
            'knee_osteoarthritis', 'patellofemoral_syndrome',
            'total_hip_arthroplasty_posterior', 'total_hip_arthroplasty_anterior',
            'hip_fracture', 'hip_osteoarthritis',
            'rotator_cuff_repair', 'frozen_shoulder', 'shoulder_instability',
            'lumbar_disc_herniation', 'lumbar_fusion', 'spinal_stenosis',
            'ankle_fracture', 'ankle_sprain', 'achilles_tendinopathy',
            'achilles_repair', 'plantar_fasciitis',
            'distal_radius_fracture', 'carpal_tunnel_syndrome', 'lateral_epicondylitis',
            'rheumatoid_arthritis', 'hand_osteoarthritis'
        )
    ''')
