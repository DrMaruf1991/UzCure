#!/usr/bin/env python3
"""
PHI Encryption Key Rotation Script
====================================
Re-encrypts every encrypted column from ENCRYPTION_KEY_V1 to ENCRYPTION_KEY_V2.

Usage:
    ENCRYPTION_KEY_V1=<old> ENCRYPTION_KEY_V2=<new> DATABASE_URL=<url> \
        python scripts/rotate_phi_encryption.py

Steps for a safe zero-downtime rotation:
  1. Generate a new key:
         python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
  2. Deploy the application with BOTH keys set (MultiFernet mode).
     New writes already use V2; old reads still work via V1 fallback.
  3. Run THIS script. It re-encrypts every V1 value to V2 and then VERIFIES every
     encrypted column again.
  4. Remove ENCRYPTION_KEY_V1 only when the script exits 0 and prints
     "SAFE TO REMOVE ENCRYPTION_KEY_V1". Any other outcome means some value is
     still readable only with V1 (or with neither key) and V1 must stay.

WHAT IS ROTATED (DA-6)
----------------------
The columns are DERIVED from the ORM metadata: every column whose type is one
of the encrypted TypeDecorators in app/core/encryption.py (EncryptedString,
EncryptedText, EncryptedDate, EncryptedFloat, EncryptedJSON). The script used
to carry a hand-written list of two tables (patients, users -- five of whose
listed patient columns no longer exist) and then declared V1 removable, which
would have made every engine job, call, checkpoint and media blob, every
encrypted diagnosis, medication and consent value unreadable. A new encrypted
column is now rotated on the day it is declared.

Idempotent: values already decryptable with V2 are skipped. Never prints a
value: only table, column, counts and primary keys.
"""

from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass

BATCH_SIZE = 100


@dataclass(frozen=True)
class EncryptedColumn:
    table: str
    primary_key: tuple[str, ...]
    column: str
    binary: bool  # EncryptedJSON stores the token as bytes (LargeBinary)


def encrypted_columns(metadata) -> list[EncryptedColumn]:
    """Every column of `metadata` stored through an encrypted TypeDecorator."""
    from app.core.encryption import (
        EncryptedDate,
        EncryptedFloat,
        EncryptedJSON,
        EncryptedString,
        EncryptedText,
    )

    kinds = (EncryptedString, EncryptedText, EncryptedDate, EncryptedFloat, EncryptedJSON)
    found: list[EncryptedColumn] = []
    for table in sorted(metadata.tables.values(), key=lambda t: t.name):
        pk = tuple(c.name for c in table.primary_key.columns)
        for col in table.columns:
            if isinstance(col.type, kinds):
                if not pk:
                    raise RuntimeError(f"{table.name}.{col.name} is encrypted but the table has no primary key")
                found.append(EncryptedColumn(table.name, pk, col.name, isinstance(col.type, EncryptedJSON)))
    return found


def _token(value) -> bytes | None:
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
    else:
        raw = str(value).encode("utf-8")
    return raw or None


def rotate_column(conn, spec: EncryptedColumn, fernet_v1, fernet_v2) -> dict:
    """Re-encrypt one column, keyset-paginated by primary key, one commit per batch.

    Returns counts: rotated, already_v2, unreadable (neither key decrypts it),
    and the primary keys of unreadable rows (never values).
    """
    from cryptography.fernet import InvalidToken
    from sqlalchemy import text

    q = conn.dialect.identifier_preparer.quote
    tbl, col = q(spec.table), q(spec.column)
    pk_cols = ", ".join(q(c) for c in spec.primary_key)
    counts = {"rotated": 0, "already_v2": 0, "unreadable": 0, "unreadable_keys": []}
    last: tuple | None = None
    while True:
        where = f"{col} IS NOT NULL"
        params: dict = {"limit": BATCH_SIZE}
        if last is not None:
            where += f" AND ({pk_cols}) > ({', '.join(f':k{i}' for i in range(len(last)))})"
            params.update({f"k{i}": v for i, v in enumerate(last)})
        rows = conn.execute(
            text(f"SELECT {pk_cols}, {col} FROM {tbl} WHERE {where} ORDER BY {pk_cols} LIMIT :limit"),
            params,
        ).all()
        if not rows:
            break
        for row in rows:
            key = tuple(row[: len(spec.primary_key)])
            token = _token(row[-1])
            if token is None:
                continue
            try:
                fernet_v2.decrypt(token)
                counts["already_v2"] += 1
                continue
            except InvalidToken:
                pass
            try:
                plaintext = fernet_v1.decrypt(token)
            except InvalidToken:
                counts["unreadable"] += 1
                counts["unreadable_keys"].append(key)
                continue
            new = fernet_v2.encrypt(plaintext)
            value = new if spec.binary else new.decode("utf-8")
            conn.execute(
                text(
                    f"UPDATE {tbl} SET {col} = :v WHERE "
                    + " AND ".join(f"{q(c)} = :p{i}" for i, c in enumerate(spec.primary_key))
                ),
                {"v": value, **{f"p{i}": v for i, v in enumerate(key)}},
            )
            counts["rotated"] += 1
        conn.commit()
        last = tuple(rows[-1][: len(spec.primary_key)])
        if len(rows) < BATCH_SIZE:
            break
    return counts


def not_on_v2(conn, spec: EncryptedColumn, fernet_v2) -> int:
    """Values in this column that V2 alone cannot decrypt (the verification pass)."""
    from cryptography.fernet import InvalidToken
    from sqlalchemy import text

    q = conn.dialect.identifier_preparer.quote
    remaining = 0
    for (value,) in conn.execute(
        text(f"SELECT {q(spec.column)} FROM {q(spec.table)} WHERE {q(spec.column)} IS NOT NULL")
    ):
        token = _token(value)
        if token is None:
            continue
        try:
            fernet_v2.decrypt(token)
        except InvalidToken:
            remaining += 1
    return remaining


def rotate_all(engine, specs: list[EncryptedColumn], fernet_v1, fernet_v2, out=print) -> bool:
    """Rotate every column, then verify every column. True only if V1 is removable."""
    from sqlalchemy import inspect

    existing = set(inspect(engine).get_table_names())
    missing_tables = sorted({s.table for s in specs} - existing)
    for name in missing_tables:
        out(f"  [NOTE] {name}: declared encrypted, table absent in this database (no data)")
    present = [s for s in specs if s.table in existing]
    with engine.connect() as conn:
        for spec in present:
            counts = rotate_column(conn, spec, fernet_v1, fernet_v2)
            out(
                f"  {spec.table}.{spec.column}: rotated {counts['rotated']}, "
                f"already V2 {counts['already_v2']}, unreadable {counts['unreadable']}"
            )
            for key in counts["unreadable_keys"][:20]:
                out(f"    [WARNING] {spec.table}.{spec.column} key {key}: neither key decrypts it")
        remaining = {f"{s.table}.{s.column}": not_on_v2(conn, s, fernet_v2) for s in present}
    blocked = {k: v for k, v in remaining.items() if v}
    if blocked:
        out("VERIFICATION FAILED: values still not readable with ENCRYPTION_KEY_V2:")
        for name, count in sorted(blocked.items()):
            out(f"  {name}: {count}")
        out("DO NOT remove ENCRYPTION_KEY_V1. Fix or account for these rows, then re-run.")
        return False
    out(f"Verified {len(present)} encrypted columns: every value decrypts with ENCRYPTION_KEY_V2.")
    out("SAFE TO REMOVE ENCRYPTION_KEY_V1")
    return True


def main() -> int:
    from cryptography.fernet import Fernet

    key_v1 = os.environ.get("ENCRYPTION_KEY_V1", "")
    key_v2 = os.environ.get("ENCRYPTION_KEY_V2", "")
    database_url = os.environ.get("DATABASE_URL", "")
    for name, value in (("ENCRYPTION_KEY_V1", key_v1), ("ENCRYPTION_KEY_V2", key_v2), ("DATABASE_URL", database_url)):
        if not value:
            print(f"[ERROR] {name} is not set.")
            return 1
    try:
        fernet_v1, fernet_v2 = Fernet(key_v1.encode()), Fernet(key_v2.encode())
    except Exception as e:
        print(f"[ERROR] invalid Fernet key: {type(e).__name__}")
        return 1

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from sqlalchemy import create_engine

    import app.models  # noqa: F401  (registers every model on Base.metadata)
    from app.db.database import Base

    specs = encrypted_columns(Base.metadata)
    print(f"PHI key rotation V1 -> V2 over {len(specs)} encrypted columns")
    start = time.time()
    # A system process: no tenant row policy may hide a row from the rotation.
    engine = create_engine(
        database_url, connect_args={"options": "-c app.bypass_rls=on"}
    ) if database_url.startswith("postgres") else create_engine(database_url)
    ok = rotate_all(engine, specs, fernet_v1, fernet_v2)
    print(f"Finished in {time.time() - start:.1f}s")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
