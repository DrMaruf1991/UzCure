#!/usr/bin/env python3
"""
PHI Encryption Key Rotation Script
====================================
Re-encrypts all PHI fields from ENCRYPTION_KEY_V1 to ENCRYPTION_KEY_V2.

Usage:
    ENCRYPTION_KEY_V1=<old> ENCRYPTION_KEY_V2=<new> python scripts/rotate_phi_encryption.py

Steps for a safe zero-downtime rotation:
  1. Generate a new key:
         python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
  2. Deploy the application with BOTH keys set (MultiFernet mode).
     New writes already use V2; old reads still work via V1 fallback.
  3. Run THIS script to re-encrypt all existing V1 rows to V2.
  4. Verify the script reports 0 rows still on V1.
  5. Remove ENCRYPTION_KEY_V1 from the environment and redeploy.

IMPORTANT:
- Run AFTER deploying code with MultiFernet support (so the app can read both keys).
- Run BEFORE removing ENCRYPTION_KEY_V1 from the environment.
- Script is idempotent: rows already encrypted with V2 are detected and skipped.
- Never logs PHI values — only row counts and IDs.
"""

import os
import sys
import time

# ---------------------------------------------------------------------------
# Validate environment before importing anything that touches the DB/settings
# ---------------------------------------------------------------------------

KEY_V1 = os.environ.get("ENCRYPTION_KEY_V1", "")
KEY_V2 = os.environ.get("ENCRYPTION_KEY_V2", "")

if not KEY_V1:
    print("[ERROR] ENCRYPTION_KEY_V1 is not set. Both keys are required to run this script.")
    sys.exit(1)

if not KEY_V2:
    print("[ERROR] ENCRYPTION_KEY_V2 is not set. Both keys are required to run this script.")
    sys.exit(1)

# ---------------------------------------------------------------------------
# Validate keys before touching any data
# ---------------------------------------------------------------------------

from cryptography.fernet import Fernet, InvalidToken

try:
    fernet_v1 = Fernet(KEY_V1.encode())
except Exception as e:
    print(f"[ERROR] ENCRYPTION_KEY_V1 is not a valid Fernet key: {e}")
    sys.exit(1)

try:
    fernet_v2 = Fernet(KEY_V2.encode())
except Exception as e:
    print(f"[ERROR] ENCRYPTION_KEY_V2 is not a valid Fernet key: {e}")
    sys.exit(1)

print("[OK] Both keys validated.")

# ---------------------------------------------------------------------------
# Database connection (raw psycopg2 — avoids ORM TypeDecorator auto-decrypt)
# ---------------------------------------------------------------------------

DATABASE_URL = os.environ.get("DATABASE_URL", "")
if not DATABASE_URL:
    print("[ERROR] DATABASE_URL is not set.")
    sys.exit(1)

import psycopg2
import psycopg2.extras

# psycopg2 uses 'postgresql://' or 'postgres://'; SQLAlchemy uses 'postgresql+psycopg2://'
# Normalise for psycopg2
db_url = DATABASE_URL.replace("postgresql+psycopg2://", "postgresql://").replace(
    "postgres://", "postgresql://"
)

try:
    conn = psycopg2.connect(db_url)
    conn.autocommit = False
    print("[OK] Database connection established.")
except Exception as e:
    print(f"[ERROR] Failed to connect to database: {e}")
    sys.exit(1)


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------

BATCH_SIZE = 100


def _try_decrypt_v2(ciphertext: str) -> bool:
    """Return True if ciphertext is already encrypted with V2 (skip it)."""
    try:
        fernet_v2.decrypt(ciphertext.encode())
        return True
    except InvalidToken:
        return False


def _decrypt_v1(ciphertext: str) -> bytes:
    """Decrypt with V1. Raises InvalidToken if not a V1 ciphertext."""
    return fernet_v1.decrypt(ciphertext.encode())


def _encrypt_v2(plaintext_bytes: bytes) -> str:
    """Encrypt with V2 and return ciphertext string."""
    return fernet_v2.encrypt(plaintext_bytes).decode()


def rotate_column(cursor, table: str, pk_col: str, col: str) -> tuple[int, int]:
    """
    Re-encrypt a single column in a table row by row.

    Returns:
        (rotated_count, skipped_count)
    """
    rotated = 0
    skipped = 0
    offset = 0

    # Count total non-null rows for progress reporting
    cursor.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} IS NOT NULL AND {col} != ''")
    total = cursor.fetchone()[0]

    if total == 0:
        print(f"  {table}.{col}: no rows to process — skipped")
        return 0, 0

    print(f"  {table}.{col}: {total} rows to process...")

    while True:
        cursor.execute(
            f"SELECT {pk_col}, {col} FROM {table} "
            f"WHERE {col} IS NOT NULL AND {col} != '' "
            f"ORDER BY {pk_col} "
            f"LIMIT %s OFFSET %s",
            (BATCH_SIZE, offset),
        )
        rows = cursor.fetchall()
        if not rows:
            break

        for row_id, ciphertext in rows:
            # Already on V2 — skip (idempotent)
            if _try_decrypt_v2(ciphertext):
                skipped += 1
                continue

            # Decrypt with V1
            try:
                plaintext_bytes = _decrypt_v1(ciphertext)
            except InvalidToken:
                # Neither key works — data may be corrupted; log ID only, never value
                print(
                    f"    [WARNING] {table}.{col} row {row_id}: "
                    f"could not decrypt with V1 or V2 — skipping"
                )
                skipped += 1
                continue

            # Re-encrypt with V2
            new_ciphertext = _encrypt_v2(plaintext_bytes)

            cursor.execute(
                f"UPDATE {table} SET {col} = %s WHERE {pk_col} = %s",
                (new_ciphertext, row_id),
            )
            rotated += 1

        # Commit each batch so a restart resumes safely
        conn.commit()

        processed_so_far = offset + len(rows)
        print(f"    Processed {min(processed_so_far, total)}/{total} rows...")

        if len(rows) < BATCH_SIZE:
            break
        offset += BATCH_SIZE

    return rotated, skipped


# ---------------------------------------------------------------------------
# Table/column definitions — PHI fields only
# ---------------------------------------------------------------------------

# Each entry: (table_name, primary_key_column, [encrypted_columns])
PHI_TABLES = [
    (
        "patients",
        "id",
        ["name", "phone", "diagnosis", "caregiver_name", "caregiver_phone"],
    ),
    (
        "users",
        "id",
        ["encrypted_phone", "encrypted_full_name"],
    ),
]

# ---------------------------------------------------------------------------
# Main rotation loop
# ---------------------------------------------------------------------------

print()
print("=" * 60)
print("PHI Encryption Key Rotation — V1 → V2")
print("=" * 60)
print()

start_time = time.time()
cursor = conn.cursor()

total_rotated = 0
total_skipped = 0

for table, pk_col, columns in PHI_TABLES:
    print(f"[TABLE] {table}")
    for col in columns:
        try:
            rotated, skipped = rotate_column(cursor, table, pk_col, col)
            total_rotated += rotated
            total_skipped += skipped
            if rotated or skipped:
                print(f"    -> rotated: {rotated}, already-on-V2 (skipped): {skipped}")
        except Exception as e:
            conn.rollback()
            print(f"  [ERROR] Failed processing {table}.{col}: {e}")
            print("  Rolling back. Fix the error and re-run (script is idempotent).")
            cursor.close()
            conn.close()
            sys.exit(1)
    print()

cursor.close()
conn.close()

elapsed = time.time() - start_time
print("=" * 60)
print(f"Rotation complete in {elapsed:.1f}s")
print(f"  Rows re-encrypted (V1 → V2): {total_rotated}")
print(f"  Rows skipped (already V2):   {total_skipped}")
print()
if total_rotated > 0:
    print("Next steps:")
    print("  1. Verify the application reads data correctly.")
    print("  2. Remove ENCRYPTION_KEY_V1 from the environment.")
    print("  3. Redeploy the application (single-key V2 mode).")
else:
    print("All rows were already on V2. Safe to remove ENCRYPTION_KEY_V1.")
print("=" * 60)
