"""encrypt_user_phi_fields

HIPAA Compliance: Encrypt User PHI fields (phone, full_name)

This migration adds encrypted versions of PHI fields in the users table
and migrates existing data from plaintext to encrypted storage.

Changes:
- Add encrypted_phone column (encrypted storage)
- Add encrypted_full_name column (encrypted storage)
- Add phone_hash column (SHA256 for searchability)
- Migrate data from phone -> encrypted_phone
- Migrate data from full_name -> encrypted_full_name
- Generate phone_hash for existing phones
- Drop old plaintext columns

Revision ID: 14553b8142df
Revises: b39ad7ab185f
Create Date: 2026-04-03 15:55:10.900448

"""
from typing import Sequence, Union
import hashlib
import os

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = '14553b8142df'
down_revision: Union[str, None] = 'b39ad7ab185f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def hash_field(value: str) -> str:
    """Generate SHA256 hash for search indexing."""
    if not value:
        return ""
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def encrypt_value(plaintext: str) -> str:
    """
    Encrypt plaintext using Fernet.
    Must match app.core.encryption.FieldEncryption.encrypt()
    """
    if not plaintext:
        return plaintext
    
    from cryptography.fernet import Fernet
    
    key = os.environ.get("ENCRYPTION_KEY_V1", "")
    if not key:
        raise ValueError(
            "ENCRYPTION_KEY_V1 environment variable required for migration. "
            "Generate with: python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
        )
    
    fernet = Fernet(key.encode() if isinstance(key, str) else key)
    encrypted_bytes = fernet.encrypt(plaintext.encode('utf-8'))
    return encrypted_bytes.decode('utf-8')


def upgrade() -> None:
    """
    Add encrypted PHI columns and migrate existing data.
    """
    # Step 1: Add new encrypted columns (nullable initially for migration)
    # Use IF NOT EXISTS to handle idempotent runs (Alembic branching can replay migrations)
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS encrypted_phone VARCHAR(512)")
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS encrypted_full_name VARCHAR(512)")
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS phone_hash VARCHAR(64)")
    
    # Step 2: Migrate existing data from plaintext to encrypted
    # Get database connection
    connection = op.get_bind()
    
    # Fetch all users with phone or full_name
    users = connection.execute(text(
        "SELECT id, phone, full_name FROM users WHERE phone IS NOT NULL OR full_name IS NOT NULL"
    )).fetchall()
    
    print(f"Migrating {len(users)} users with PHI data...")
    
    # Encrypt and update each user
    for user in users:
        user_id, phone, full_name = user
        
        encrypted_phone = None
        phone_hash_value = None
        encrypted_full_name = None
        
        if phone:
            try:
                encrypted_phone = encrypt_value(phone)
                phone_hash_value = hash_field(phone)
            except Exception as e:
                print(f"Warning: Failed to encrypt phone for user {user_id}: {e}")
        
        if full_name:
            try:
                encrypted_full_name = encrypt_value(full_name)
            except Exception as e:
                print(f"Warning: Failed to encrypt full_name for user {user_id}: {e}")
        
        # Update user with encrypted values
        connection.execute(
            text(
                """
                UPDATE users 
                SET encrypted_phone = :encrypted_phone,
                    phone_hash = :phone_hash,
                    encrypted_full_name = :encrypted_full_name
                WHERE id = :user_id
                """
            ),
            {
                "encrypted_phone": encrypted_phone,
                "phone_hash": phone_hash_value,
                "encrypted_full_name": encrypted_full_name,
                "user_id": user_id
            }
        )
    
    print("Data migration complete!")
    
    # Step 3: Create index on phone_hash for fast lookups
    op.execute("CREATE INDEX IF NOT EXISTS ix_users_phone_hash ON users (phone_hash)")

    # Step 4: Drop old plaintext columns (IF EXISTS for idempotency)
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_phone_key")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS phone")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS full_name")
    
    print("Migration v827 (encrypt_user_phi_fields) completed successfully!")


def downgrade() -> None:
    """
    Rollback: Restore plaintext columns from encrypted data.
    
    WARNING: This requires ENCRYPTION_KEY_V1 to decrypt data.
    """
    from cryptography.fernet import Fernet
    
    key = os.environ.get("ENCRYPTION_KEY_V1", "")
    if not key:
        raise ValueError("ENCRYPTION_KEY_V1 required for downgrade to decrypt data")
    
    fernet = Fernet(key.encode() if isinstance(key, str) else key)
    
    # Step 1: Re-add plaintext columns
    op.add_column('users', sa.Column('phone', sa.String(20), nullable=True))
    op.add_column('users', sa.Column('full_name', sa.String(100), nullable=True))
    
    # Step 2: Decrypt data back to plaintext
    connection = op.get_bind()
    
    users = connection.execute(text(
        "SELECT id, encrypted_phone, encrypted_full_name FROM users WHERE encrypted_phone IS NOT NULL OR encrypted_full_name IS NOT NULL"
    )).fetchall()
    
    for user in users:
        user_id, encrypted_phone, encrypted_full_name = user
        
        phone = None
        full_name = None
        
        if encrypted_phone:
            try:
                phone = fernet.decrypt(encrypted_phone.encode('utf-8')).decode('utf-8')
            except Exception as e:
                print(f"Warning: Failed to decrypt phone for user {user_id}: {e}")
        
        if encrypted_full_name:
            try:
                full_name = fernet.decrypt(encrypted_full_name.encode('utf-8')).decode('utf-8')
            except Exception as e:
                print(f"Warning: Failed to decrypt full_name for user {user_id}: {e}")
        
        connection.execute(
            text("UPDATE users SET phone = :phone, full_name = :full_name WHERE id = :user_id"),
            {"phone": phone, "full_name": full_name, "user_id": user_id}
        )
    
    # No connection.commit() here: it ended the transaction alembic opened for
    # the whole run, every later downgrade step ran in a fresh transaction nobody
    # committed, and `alembic downgrade base` reported success while PostgreSQL
    # rolled all of it back (measured 2026-10-05: 146 tables left, version
    # v832/14553b8142df after a "successful" downgrade).
    
    # Step 3: Restore unique constraint on phone
    op.create_unique_constraint('users_phone_key', 'users', ['phone'])
    
    # Step 4: Drop encrypted columns
    op.drop_index('ix_users_phone_hash', table_name='users')
    op.drop_column('users', 'phone_hash')
    op.drop_column('users', 'encrypted_full_name')
    op.drop_column('users', 'encrypted_phone')
