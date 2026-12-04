"""Add missing condition codes to condition_precautions table.

Revision ID: v098_missing_conditions
Revises: v097_cardiac_conditions
Create Date: 2026-01-31
"""
from alembic import op
import sqlalchemy as sa
from datetime import datetime

revision = 'v098_missing_conditions'
down_revision = 'v097_cardiac_conditions'
branch_labels = None
depends_on = None

MISSING_NEURO_CONDITIONS = [
    ('alzheimer', 'Alzheimers Disease'),
    ('bilateral_vestibulopathy', 'Bilateral Vestibulopathy'),
    ('brachial_plexus_injury', 'Brachial Plexus Injury'),
    ('carpal_tunnel', 'Carpal Tunnel Syndrome'),
    ('cervical_myelopathy', 'Cervical Myelopathy'),
    ('charcot_marie_tooth', 'Charcot-Marie-Tooth Disease'),
    ('cidp', 'Chronic Inflammatory Demyelinating Polyneuropathy'),
    ('facial_palsy', 'Facial Palsy'),
    ('friedreich_ataxia', 'Friedreichs Ataxia'),
    ('head_neck_cancer', 'Head and Neck Cancer Rehabilitation'),
    ('lewy_body_dementia', 'Lewy Body Dementia'),
    ('lumbar_stenosis', 'Lumbar Spinal Stenosis'),
    ('meniere', 'Menieres Disease'),
    ('motor_neuron_disease', 'Motor Neuron Disease'),
    ('ms_spinal', 'Multiple Sclerosis Spinal Form'),
    ('muscular_dystrophy', 'Muscular Dystrophy'),
    ('nmosd_spinal', 'Neuromyelitis Optica Spectrum Disorder'),
    ('normal_pressure_hydrocephalus', 'Normal Pressure Hydrocephalus'),
    ('parkinson_plus', 'Parkinson-Plus Syndromes'),
    ('peripheral_neuropathy', 'Peripheral Neuropathy'),
    ('spinal_muscular_atrophy', 'Spinal Muscular Atrophy'),
    ('syringomyelia', 'Syringomyelia'),
    ('transverse_myelitis', 'Transverse Myelitis'),
]


def upgrade() -> None:
    conn = op.get_bind()
    for code, name in MISSING_NEURO_CONDITIONS:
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
    for code, _ in MISSING_NEURO_CONDITIONS:
        conn.execute(
            sa.text("DELETE FROM condition_precautions WHERE condition_code = :code"),
            {"code": code}
        )
