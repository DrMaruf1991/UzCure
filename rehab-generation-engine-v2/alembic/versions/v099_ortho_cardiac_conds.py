"""Add missing condition codes used by ortho/cardiac registries.

Revision ID: v099_missing_ortho_cardiac_conditions
Revises: v098_missing_conditions
Create Date: 2026-01-31
"""
from alembic import op
import sqlalchemy as sa
from datetime import datetime

revision = 'v099_ortho_cardiac_conds'
down_revision = 'v098_missing_conditions'
branch_labels = None
depends_on = None

# Missing condition codes found in registries but not seeded
MISSING_CONDITIONS = [
    ('acl_deficiency', 'ACL Deficiency'),
    ('ankle_osteoarthritis', 'Ankle Osteoarthritis'),
    ('disc_bulge', 'Disc Bulge'),
    ('dvt_prevention', 'DVT Prevention'),
    ('elbow_arthritis', 'Elbow Arthritis'),
    ('elbow_fracture', 'Elbow Fracture'),
    ('hand_arthritis', 'Hand Arthritis'),
    ('hip_impingement', 'Hip Impingement'),
    ('it_band_syndrome', 'IT Band Syndrome'),
    ('low_back_pain', 'Low Back Pain'),
    ('morton_neuroma', 'Morton Neuroma'),
    ('peroneal_tendinopathy', 'Peroneal Tendinopathy'),
    ('piriformis_syndrome', 'Piriformis Syndrome'),
    ('post_elbow_surgery', 'Post Elbow Surgery'),
    ('postural_dysfunction', 'Postural Dysfunction'),
    ('rotator_cuff_tendinopathy', 'Rotator Cuff Tendinopathy'),
    ('shoulder_arthroplasty', 'Shoulder Arthroplasty'),
    ('shoulder_fracture', 'Shoulder Fracture'),
    ('shoulder_impingement', 'Shoulder Impingement'),
    ('spondylolisthesis', 'Spondylolisthesis'),
    ('thoracic_outlet_syndrome', 'Thoracic Outlet Syndrome'),
    ('thoracic_stiffness', 'Thoracic Stiffness'),
    ('total_hip_arthroplasty', 'Total Hip Arthroplasty'),
    ('trochanteric_bursitis', 'Trochanteric Bursitis'),
    ('wrist_arthritis', 'Wrist Arthritis'),
    ('wrist_tendinopathy', 'Wrist Tendinopathy'),
]


def upgrade() -> None:
    conn = op.get_bind()
    for code, name in MISSING_CONDITIONS:
        conn.execute(
            sa.text(
                "INSERT INTO condition_precautions (condition_code, condition_name, created_at) "
                "VALUES (:code, :name, :created) "
                "ON CONFLICT (condition_code) DO NOTHING"
            ),
            {"code": code, "name": name, "created": datetime.utcnow()}
        )


def downgrade() -> None:
    conn = op.get_bind()
    for code, _ in MISSING_CONDITIONS:
        conn.execute(
            sa.text("DELETE FROM condition_precautions WHERE condition_code = :code"),
            {"code": code}
        )
