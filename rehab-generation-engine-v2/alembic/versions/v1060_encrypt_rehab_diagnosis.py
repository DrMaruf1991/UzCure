"""Encrypt rehab-plan diagnosis and add a keyed blind index.

Revision ID: v1060_encrypt_rehab_diagnosis
Revises: v1059_reset_assignment_guard_false_positives
Create Date: 2026-08-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from cryptography.fernet import InvalidToken

def _frozen(name):
    """A helper frozen in alembic/frozen (DD-9): never the live application module."""
    import importlib.util
    import sys
    from pathlib import Path

    key = f"alembic_frozen_{name}"
    if key not in sys.modules:
        path = Path(__file__).resolve().parents[1] / "frozen" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


_frozen_module = _frozen("encryption_20261005")
blind_index_field = _frozen_module.blind_index_field
get_encryptor = _frozen_module.get_encryptor

revision = "v1060_encrypt_rehab_diagnosis"
down_revision = "v1059_reset_assignment_guard_false_positives"
branch_labels = None
depends_on = None


def _decrypt_if_ciphertext(value: str, encryptor) -> tuple[str, bool]:
    """Use authenticated decryption, never a collision-prone token prefix guess."""
    try:
        token = value.encode("utf-8")
        return encryptor.fernet.decrypt(token).decode("utf-8"), True
    except InvalidToken:
        return value, False


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())

    if "invite_tokens" in tables:
        op.alter_column(
            "invite_tokens",
            "diagnosis_hint",
            existing_type=sa.String(length=500),
            type_=sa.Text(),
            existing_nullable=True,
        )

    if "baseline_assessments" in tables:
        secondary_rows = bind.execute(
            sa.text(
                "SELECT id, secondary_diagnoses::text AS secondary_diagnoses "
                "FROM baseline_assessments "
                "WHERE secondary_diagnoses IS NOT NULL"
            )
        ).fetchall()
        op.alter_column(
            "baseline_assessments",
            "secondary_diagnoses",
            existing_type=sa.JSON(),
            type_=sa.LargeBinary(),
            existing_nullable=True,
            postgresql_using="NULL::bytea",
        )
        encryptor = get_encryptor()
        for row in secondary_rows:
            plaintext = str(row.secondary_diagnoses)
            bind.execute(
                sa.text(
                    "UPDATE baseline_assessments SET secondary_diagnoses = :value WHERE id = :id"
                ),
                {"value": encryptor.encrypt(plaintext).encode("utf-8"), "id": row.id},
            )

    if "rehab_plans" not in tables:
        return

    op.alter_column(
        "rehab_plans",
        "diagnosis",
        existing_type=sa.String(length=500),
        type_=sa.Text(),
        existing_nullable=False,
    )
    op.add_column("rehab_plans", sa.Column("diagnosis_hash", sa.String(length=67), nullable=True))

    encryptor = get_encryptor()
    rows = bind.execute(sa.text("SELECT id, diagnosis FROM rehab_plans")).fetchall()
    for row in rows:
        value = str(row.diagnosis)
        plain, already_encrypted = _decrypt_if_ciphertext(value, encryptor)
        encrypted = value if already_encrypted else encryptor.encrypt(plain)
        bind.execute(
            sa.text(
                "UPDATE rehab_plans SET diagnosis = :diagnosis, diagnosis_hash = :hash WHERE id = :id"
            ),
            {
                "diagnosis": encrypted,
                "hash": blind_index_field(plain, context="rehab_plans.diagnosis"),
                "id": row.id,
            },
        )

    op.alter_column("rehab_plans", "diagnosis_hash", existing_type=sa.String(67), nullable=False)
    op.create_index("ix_rehab_plans_diagnosis_hash", "rehab_plans", ["diagnosis_hash"])


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    encryptor = get_encryptor()

    if "rehab_plans" in tables:
        rows = bind.execute(sa.text("SELECT id, diagnosis FROM rehab_plans")).fetchall()
        for row in rows:
            value = str(row.diagnosis)
            plain, encrypted = _decrypt_if_ciphertext(value, encryptor)
            if encrypted:
                bind.execute(
                    sa.text("UPDATE rehab_plans SET diagnosis = :value WHERE id = :id"),
                    {"value": plain, "id": row.id},
                )
        op.drop_index("ix_rehab_plans_diagnosis_hash", table_name="rehab_plans")
        op.drop_column("rehab_plans", "diagnosis_hash")
        op.alter_column(
            "rehab_plans",
            "diagnosis",
            existing_type=sa.Text(),
            type_=sa.String(length=500),
            existing_nullable=False,
        )

    if "invite_tokens" in tables:
        rows = bind.execute(
            sa.text("SELECT id, diagnosis_hint FROM invite_tokens WHERE diagnosis_hint IS NOT NULL")
        ).fetchall()
        for row in rows:
            value = str(row.diagnosis_hint)
            plain, encrypted = _decrypt_if_ciphertext(value, encryptor)
            if encrypted:
                bind.execute(
                    sa.text("UPDATE invite_tokens SET diagnosis_hint = :value WHERE id = :id"),
                    {"value": plain, "id": row.id},
                )
        op.alter_column(
            "invite_tokens",
            "diagnosis_hint",
            existing_type=sa.Text(),
            type_=sa.String(length=500),
            existing_nullable=True,
        )

    if "baseline_assessments" in tables:
        rows = bind.execute(
            sa.text(
                "SELECT id, secondary_diagnoses FROM baseline_assessments "
                "WHERE secondary_diagnoses IS NOT NULL"
            )
        ).fetchall()
        decoded: list[tuple[int, str]] = []
        for row in rows:
            raw = bytes(row.secondary_diagnoses).decode("utf-8")
            plain, encrypted = _decrypt_if_ciphertext(raw, encryptor)
            decoded.append((row.id, plain if encrypted else raw))
        op.alter_column(
            "baseline_assessments",
            "secondary_diagnoses",
            existing_type=sa.LargeBinary(),
            type_=sa.JSON(),
            existing_nullable=True,
            postgresql_using="NULL::json",
        )
        for row_id, value in decoded:
            bind.execute(
                sa.text(
                    "UPDATE baseline_assessments SET secondary_diagnoses = CAST(:value AS JSON) "
                    "WHERE id = :id"
                ),
                {"value": value, "id": row_id},
            )
