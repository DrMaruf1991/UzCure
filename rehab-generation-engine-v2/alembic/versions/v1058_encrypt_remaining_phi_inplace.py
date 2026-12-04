"""v1058: encrypt the remaining plaintext PHI in-place (diagnoses, MDT/SMS phones).

Reproduced on the LIVE deployed system before writing this. ``GET /health`` with
``X-Internal-Probe`` reports each subsystem's own condition, and it said:

    phi_at_rest {"checked": 27, "encrypted": 17, "reviewed_exemptions": 11,
                 "ok": false,
                 "plaintext": ["baseline_assessments.diagnosis_date",
                               "baseline_assessments.diagnosis_details",
                               "baseline_assessments.diagnosis_icd10",
                               "baseline_assessments.primary_diagnosis",
                               "invite_tokens.diagnosis_hint",
                               "mdt_members.phone",
                               "rehab_plans.diagnosis",
                               "rehab_plans.diagnosis_icd_code",
                               "rehab_plans.diagnosis_stage",
                               "sms_jobs.phone"]}

17 encrypted + 10 plaintext = the 27 checked, so these are NOT among the 11
reviewed exemptions: patient diagnoses and phone numbers genuinely sitting in
plaintext on a production medical platform.

ROOT (not a missing capability — a per-column omission)

``EncryptedString`` exists and is used correctly elsewhere:

    invite_token.py:53  patient_name    = Column(EncryptedString(512), ...)
    caregiver.py:29-30  caregiver_name  = Column(EncryptedString(512), ...)

while these stayed plain:

    rehab_plan.py:103   diagnosis       = Column(String(500), ...)

`invite_tokens` encrypts `patient_name` and NOT `diagnosis_hint` in the same
file, which is what identifies this as oversight rather than design.

TWO COLUMNS FROM THE PLAINTEXT LIST ARE DELIBERATELY EXCLUDED HERE
------------------------------------------------------------------
Both would have been silent regressions, and both were found by tracing the
call sites rather than trusting the health list:

1. ``rehab_plans.diagnosis`` — queried at SQL level in three places:
       doctor_analytics.py:151   .group_by(RehabPlan.diagnosis)
       analytics_service.py:267  .group_by(RehabPlan.diagnosis)
       analytics_service.py:291  RehabPlan.diagnosis.ilike(f"%{diagnosis}%")
   GROUP BY over Fernet ciphertext yields one group per row (every diagnosis
   looks unique, so the analytics breakdown becomes meaningless) and ILIKE over
   ciphertext matches nothing (diagnosis search silently returns empty).
   Encrypting it needs a searchable-hash companion — the ``users.phone_hash``
   pattern — plus a rewrite of those three call sites. Out of scope here, and
   left plaintext DELIBERATELY so the health probe keeps reporting it.

2. ``baseline_assessments.diagnosis_date`` — it is ``Column(DateTime)``, not a
   string. Encrypting means converting the column to text, which destroys date
   ordering, comparison and the ORM type contract for marginal benefit on a
   date. This is the same call v1004 made for structured numerics, and it
   belongs in the reviewed-exemption list rather than in a migration.

Fields encrypted here (free-text / identifying PHI, zero SQL query sites):
  baseline_assessments : primary_diagnosis  VARCHAR(255) -> VARCHAR(512)
                         diagnosis_icd10    VARCHAR(20)  -> VARCHAR(512)
                         diagnosis_details  TEXT (shape unchanged)
  invite_tokens        : diagnosis_hint     (widened if VARCHAR)
  rehab_plans          : diagnosis_icd_code VARCHAR(20)  -> VARCHAR(512)
                         diagnosis_stage    VARCHAR(100) -> VARCHAR(512)
  mdt_members          : phone              -> VARCHAR(512)
  sms_jobs             : phone              VARCHAR(20)  -> VARCHAR(512)

``sms_jobs.phone`` carries ``index=True``. The index is useless once the value
is ciphertext (no equality lookup exists — verified 0 query sites), so it is
dropped to stop it costing writes for nothing.

Idempotent: the encrypt step skips any value already in Fernet form ("gAAAA"
prefix), so a partial or repeated run never double-encrypts.

Reversible: downgrade() decrypts BEFORE narrowing the columns, otherwise the
width reduction would truncate or raise on ciphertext.

WARNING: upgrade() rewrites live PHI rows. Run only against a database with a
verified, restorable backup, and validate on staging first.

Revision ID: v1058_encrypt_remaining_phi_inplace
Revises: v1057_journal_briefing_version
Create Date: 2026-08-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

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


revision = "v1058_encrypt_remaining_phi_inplace"
down_revision = "v1057_journal_briefing_version"
branch_labels = None
depends_on = None

_FERNET_PREFIX = "gAAAA"

# table -> [(column, original_length, nullable)]
_WIDEN_TO_512: dict[str, list[tuple[str, int, bool]]] = {
    "baseline_assessments": [
        ("primary_diagnosis", 255, False),
        ("diagnosis_icd10", 20, True),
    ],
    "rehab_plans": [
        ("diagnosis_icd_code", 20, True),
        ("diagnosis_stage", 100, True),
    ],
    "mdt_members": [("phone", 50, True)],
    "sms_jobs": [("phone", 20, False)],
}

# Every column whose stored value must end up as Fernet ciphertext.
_ENCRYPTED_FIELDS: dict[str, list[str]] = {
    "baseline_assessments": ["primary_diagnosis", "diagnosis_icd10", "diagnosis_details"],
    "invite_tokens": ["diagnosis_hint"],
    "rehab_plans": ["diagnosis_icd_code", "diagnosis_stage"],
    "mdt_members": ["phone"],
    "sms_jobs": ["phone"],
}

# Indexes that only made sense on plaintext.
_DEAD_INDEXES: list[tuple[str, str]] = [("sms_jobs", "ix_sms_jobs_phone")]


def _tables(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def _existing_columns(bind, table: str) -> set[str]:
    if table not in _tables(bind):
        return set()
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def _encrypt_rows(bind, table: str, columns: list[str]) -> None:
    """Encrypt plaintext in ``columns``; skip anything already encrypted."""
    _frozen_module = _frozen("encryption_20261005")
    get_encryptor = _frozen_module.get_encryptor

    enc = get_encryptor()
    cols = [c for c in columns if c in _existing_columns(bind, table)]
    if not cols:
        return

    col_list = ", ".join(cols)
    rows = bind.execute(sa.text(f"SELECT id, {col_list} FROM {table}")).fetchall()
    for row in rows:
        m = row._mapping
        updates: dict[str, str] = {}
        for c in cols:
            val = m[c]
            if val is not None and val != "" and not str(val).startswith(_FERNET_PREFIX):
                updates[c] = enc.encrypt(str(val))
        if updates:
            set_clause = ", ".join(f"{c} = :{c}" for c in updates)
            params: dict = dict(updates)
            params["row_id"] = m["id"]
            bind.execute(sa.text(f"UPDATE {table} SET {set_clause} WHERE id = :row_id"), params)


def _decrypt_rows(bind, table: str, columns: list[str]) -> None:
    """Reverse of :func:`_encrypt_rows`."""
    _frozen_module = _frozen("encryption_20261005")
    get_encryptor = _frozen_module.get_encryptor

    enc = get_encryptor()
    cols = [c for c in columns if c in _existing_columns(bind, table)]
    if not cols:
        return

    col_list = ", ".join(cols)
    rows = bind.execute(sa.text(f"SELECT id, {col_list} FROM {table}")).fetchall()
    for row in rows:
        m = row._mapping
        updates: dict[str, str] = {}
        for c in cols:
            val = m[c]
            if val is not None and str(val).startswith(_FERNET_PREFIX):
                try:
                    updates[c] = enc.decrypt(str(val))
                except Exception:
                    # A value we cannot decrypt is left as-is rather than
                    # destroyed; a failed downgrade must never lose data.
                    continue
        if updates:
            set_clause = ", ".join(f"{c} = :{c}" for c in updates)
            params: dict = dict(updates)
            params["row_id"] = m["id"]
            bind.execute(sa.text(f"UPDATE {table} SET {set_clause} WHERE id = :row_id"), params)


def upgrade() -> None:
    bind = op.get_bind()

    # 1) Widen first — ciphertext is far longer than the plaintext it replaces
    #    (an ICD code in VARCHAR(20) becomes ~180 chars of Fernet).
    for table, cols in _WIDEN_TO_512.items():
        present = _existing_columns(bind, table)
        for name, old_len, nullable in cols:
            if name in present:
                op.alter_column(
                    table,
                    name,
                    existing_type=sa.String(length=old_len),
                    type_=sa.String(length=512),
                    existing_nullable=nullable,
                )

    # 2) Encrypt in place. Idempotent — already-Fernet values are skipped.
    for table, cols in _ENCRYPTED_FIELDS.items():
        _encrypt_rows(bind, table, cols)

    # 3) Drop indexes that can no longer serve a lookup.
    insp = sa.inspect(bind)
    for table, index in _DEAD_INDEXES:
        if table in _tables(bind) and index in {i["name"] for i in insp.get_indexes(table)}:
            op.drop_index(index, table_name=table)


def downgrade() -> None:
    bind = op.get_bind()

    # 1) Decrypt BEFORE narrowing, or the width reduction truncates ciphertext.
    for table, cols in _ENCRYPTED_FIELDS.items():
        _decrypt_rows(bind, table, cols)

    # 2) Restore original widths.
    for table, cols in _WIDEN_TO_512.items():
        present = _existing_columns(bind, table)
        for name, old_len, nullable in cols:
            if name in present:
                op.alter_column(
                    table,
                    name,
                    existing_type=sa.String(length=512),
                    type_=sa.String(length=old_len),
                    existing_nullable=nullable,
                )

    # 3) Recreate the dropped index.
    insp = sa.inspect(bind)
    for table, index in _DEAD_INDEXES:
        if table in _tables(bind) and index not in {i["name"] for i in insp.get_indexes(table)}:
            op.create_index(index, table, ["phone"])
