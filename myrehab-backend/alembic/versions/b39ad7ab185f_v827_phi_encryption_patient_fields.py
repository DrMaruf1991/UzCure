"""v827_phi_encryption_patient_fields

HIPAA Compliance: Field-level encryption for PHI (164.312(a)(2)(iv))

This migration adds encryption-at-rest for patient PHI fields:
- name, phone, diagnosis (patient data)
- caregiver_name, caregiver_phone (caregiver data)

Hash columns (name_hash, phone_hash) enable search on encrypted data.

IMPORTANT: Existing data migration handled separately via data migration script.

Revision ID: b39ad7ab185f
Revises: v826_sms_security_hardening
Create Date: 2026-04-02 15:04:59.276305

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = 'b39ad7ab185f'
down_revision: Union[str, None] = 'v826_sms_security_hardening'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add hash columns for searchable encrypted fields
    op.add_column('patients', sa.Column('name_hash', sa.String(length=64), nullable=True))
    op.add_column('patients', sa.Column('phone_hash', sa.String(length=64), nullable=True))
    
    # Create indexes for hash-based search
    op.create_index(op.f('ix_patients_name_hash'), 'patients', ['name_hash'], unique=False)
    op.create_index(op.f('ix_patients_phone_hash'), 'patients', ['phone_hash'], unique=False)
    
    # Alter column types to support encrypted data (Fernet ciphertext is longer)
    # Fernet output is ~133% of input + base64 overhead
    # VARCHAR(512) can hold ~370 chars of plaintext when encrypted
    # VARCHAR(1024) for longer fields like diagnosis
    op.alter_column('patients', 'name',
                    existing_type=sa.String(100),
                    type_=sa.String(512),
                    existing_nullable=True)
    
    op.alter_column('patients', 'phone',
                    existing_type=sa.String(100),
                    type_=sa.String(512),
                    existing_nullable=True)
    
    op.alter_column('patients', 'diagnosis',
                    existing_type=sa.String(),  # TEXT or unlimited VARCHAR
                    type_=sa.String(1024),
                    existing_nullable=True)
    
    op.alter_column('patients', 'caregiver_name',
                    existing_type=sa.String(100),
                    type_=sa.String(512),
                    existing_nullable=True)
    
    op.alter_column('patients', 'caregiver_phone',
                    existing_type=sa.String(20),
                    type_=sa.String(512),
                    existing_nullable=True)
    
    # NOTE: Data migration (encrypt existing plaintext) is handled separately
    print("[OK] Columns resized for encrypted data. Run data migration script to encrypt existing PHI.")


def downgrade() -> None:
    # Revert column sizes (WARNING: may truncate encrypted data!)
    op.alter_column('patients', 'caregiver_phone',
                    existing_type=sa.String(512),
                    type_=sa.String(20),
                    existing_nullable=True)
    
    op.alter_column('patients', 'caregiver_name',
                    existing_type=sa.String(512),
                    type_=sa.String(100),
                    existing_nullable=True)
    
    op.alter_column('patients', 'diagnosis',
                    existing_type=sa.String(1024),
                    type_=sa.String(),
                    existing_nullable=True)
    
    op.alter_column('patients', 'phone',
                    existing_type=sa.String(512),
                    type_=sa.String(100),
                    existing_nullable=True)
    
    op.alter_column('patients', 'name',
                    existing_type=sa.String(512),
                    type_=sa.String(100),
                    existing_nullable=True)
    
    # Remove indexes
    op.drop_index(op.f('ix_patients_phone_hash'), table_name='patients')
    op.drop_index(op.f('ix_patients_name_hash'), table_name='patients')
    
    # Remove hash columns
    op.drop_column('patients', 'phone_hash')
    op.drop_column('patients', 'name_hash')
    
    print("[WARN]  Migration reverted. Encrypted data may be truncated!")
