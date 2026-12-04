"""Patient 360 clinical entries: a doctor's attributed, versioned statement per chart field.

Directive 2026-10-18 §4. Append-only versions (supersedes_id / version / is_current); values and
reasons are PHI and encrypted at rest by the ORM types. See app/models/patient_clinical_entry.py.
"""
import sqlalchemy as sa
from alembic import op

revision = "v1228_patient_clinical_entries"
down_revision = "v1227_metric_literal_remaining_rows"
branch_labels = None
depends_on = None

TABLE = "patient_clinical_entries"
POLICY = f"{TABLE}_patient_care_scope"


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


def policy_sql(*, strict: bool) -> list[str]:
    """The patient-care policy DDL, frozen at this revision (the patient and an actively assigned
    doctor, within the clinic; app/db/rls.py RLS_PATIENT_CARE_SCOPED_TABLES holds the same SQL and
    tests/unit/test_patient_clinical_entries_policy_is_frozen.py keeps the two equal). The host gate
    on candidate 47 (e7106903) refused the table without it: test_every_clinic_id_table_is_policied_or_documented."""
    setting = "NULLIF(current_setting('app.clinic_id', true), '')"
    user = "NULLIF(current_setting('app.user_id', true), '')"
    scoped = (
        f"{TABLE}.patient_id IN (SELECT id FROM patients WHERE patients.clinic_id = {setting}::int) "
        f"AND {user} IS NOT NULL AND ("
        f"EXISTS (SELECT 1 FROM patients p_self WHERE p_self.id = {TABLE}.patient_id "
        f"AND p_self.user_id = {user}::int) "
        f"OR EXISTS (SELECT 1 FROM doctor_patient dp_care WHERE dp_care.patient_id = {TABLE}.patient_id "
        f"AND dp_care.doctor_id = {user}::int AND dp_care.clinic_id = {setting}::int "
        "AND dp_care.status = 'active' AND dp_care.episode_ended_at IS NULL))"
    )
    if strict:
        cond = (
            "current_setting('app.bypass_rls', true) = 'on' "
            f"OR ({setting} IS NOT NULL AND {scoped})"
        )
    else:
        cond = f"{setting} IS NULL OR ({scoped})"
    return [
        f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY",
        f"DROP POLICY IF EXISTS {POLICY} ON {TABLE}",
        f"CREATE POLICY {POLICY} ON {TABLE} FOR ALL USING ({cond}) WITH CHECK ({cond})",
    ]


def upgrade():
    op.create_table(
        "patient_clinical_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("field", sa.String(64), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        # EncryptedJSON stores ciphertext BYTES (app/core/encryption.py: impl = LargeBinary), never TEXT
        # (Fable P360 F1: a TEXT column made the first recorded value unreadable on PostgreSQL;
        # the same class v1086/v1110 repaired). EncryptedText is impl = Text.
        sa.Column("value", sa.LargeBinary(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("source", sa.String(20), nullable=False, server_default="clinician"),
        sa.Column("recorded_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("supersedes_id", sa.Integer(), sa.ForeignKey("patient_clinical_entries.id"), nullable=True),
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("patient_id", "field", "version", name="uq_patient_clinical_entry_version"),
    )
    op.create_index("ix_patient_clinical_entries_patient_id", "patient_clinical_entries", ["patient_id"])
    op.create_index("ix_patient_clinical_entries_clinic_id", "patient_clinical_entries", ["clinic_id"])
    op.create_index("ix_patient_clinical_entries_field", "patient_clinical_entries", ["field"])
    op.create_index("ix_patient_clinical_entries_recorded_by", "patient_clinical_entries", ["recorded_by"])
    op.create_index("ix_patient_clinical_entries_is_current", "patient_clinical_entries", ["is_current"])
    op.create_index("ix_patient_clinical_entries_current", "patient_clinical_entries", ["patient_id", "field", "is_current"])
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for statement in policy_sql(strict=_frozen("rls_20261005").strict_rls_enabled()):
            bind.execute(sa.text(statement))


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM patient_clinical_entries LIMIT 1")).first():
        raise RuntimeError("Recorded clinical statements must be preserved; export them before downgrading")
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text(f"DROP POLICY IF EXISTS {POLICY} ON {TABLE}"))
    op.drop_table("patient_clinical_entries")
