"""Retire AI and research choices into private historical audit records.

No row is deleted or merged. Existing table-bound RLS/FKs survive the rename.
Historical patient_consent_records (including AI records) are untouched.
"""
from alembic import op
import sqlalchemy as sa

revision = "v1213_research_consent_retirement"
down_revision = "v1212_registry_reference_integrity"
branch_labels = None
depends_on = None

AI_FIELDS = ("ai_plan_generation", "ai_exercise_recommendations",
             "ai_progress_analysis", "ai_feedback_processing")
CHOICE_FIELDS = AI_FIELDS + ("data_for_research",)
# Identifying provenance stays in its original columns. Do not create another
# plaintext copy hidden inside a generic JSON field; no active writer remains.
AUDIT_FIELDS = ("consent_version", "consent_text_hash", "consented_at",
               "updated_at", "is_withdrawn", "withdrawn_at")


def _suspend_rls(bind, name):
    # The migration owner is NOBYPASSRLS. A tenant-filtered SELECT would silently
    # archive zero rows before dropping choices. DDL holds the table lock and
    # PostgreSQL rolls back this policy state with the migration on any failure.
    if bind.dialect.name != "postgresql":
        return False
    enabled = bind.execute(sa.text(
        "SELECT relrowsecurity FROM pg_class WHERE oid=CAST(:name AS regclass)"
    ), {"name": name}).scalar_one()
    if enabled:
        bind.exec_driver_sql(f"ALTER TABLE {name} DISABLE ROW LEVEL SECURITY")
    return enabled


def upgrade():
    bind = op.get_bind()
    if "ai_consents" not in sa.inspect(bind).get_table_names():
        raise RuntimeError("v1213 requires the existing ai_consents table")
    rls_enabled = _suspend_rls(bind, "ai_consents")
    op.add_column("ai_consents", sa.Column("retired_choices_audit", sa.JSON(), nullable=True))
    table = sa.Table("ai_consents", sa.MetaData(), autoload_with=bind)
    # Typed SQLAlchemy JSON binding also makes the preservation contract testable
    # on SQLite; dates are serialized explicitly, with their original offsets.
    for row in bind.execute(sa.select(table)).mappings():
        audit = {key: (row[key].isoformat() if hasattr(row[key], "isoformat") else row[key])
                 for key in CHOICE_FIELDS + AUDIT_FIELDS}
        bind.execute(table.update().where(table.c.id == row["id"]).values(retired_choices_audit=audit))
    with op.batch_alter_table("ai_consents") as batch:
        for field in CHOICE_FIELDS:
            batch.drop_column(field)
    op.rename_table("ai_consents", "retired_consent_records")
    if rls_enabled:
        bind.exec_driver_sql("ALTER TABLE retired_consent_records ENABLE ROW LEVEL SECURITY")


def _same(recorded, current):
    """A snapshot value equals the row's column (an instant compares as an instant,
    whatever offset the session that reads it uses)."""
    if hasattr(current, "isoformat"):
        if not isinstance(recorded, str):
            return False
        try:
            return type(current).fromisoformat(recorded) == current
        except ValueError:
            return False
    return recorded == current


def _refuse_if_a_snapshot_would_be_lost(bind):
    """The downgrade gives back every choice (from the snapshot) and keeps every
    audit field in its own column. What it cannot give back is a retirement
    snapshot whose audit fields no longer equal the row's columns: dropping the
    snapshot would destroy the only record of the state at retirement (R3,
    alembic/frozen/history_preservation_20261009.py states the rule). Read with
    row security suspended, so a policy-filtered empty answer never authorizes
    the drop."""
    table = sa.Table("retired_consent_records", sa.MetaData(), autoload_with=bind)
    columns = [table.c.id, table.c.retired_choices_audit] + [table.c[f] for f in AUDIT_FIELDS]
    for row in bind.execute(sa.select(*columns)).mappings():
        audit = row["retired_choices_audit"]
        if audit is None:
            continue
        if not isinstance(audit, dict) or any(
            not _same(audit.get(field), row[field]) for field in AUDIT_FIELDS
        ) or any(not isinstance(audit.get(field, False), bool) for field in CHOICE_FIELDS):
            raise RuntimeError(
                "Retired consent snapshots must be preserved; downgrade refused"
            )


def downgrade():
    bind = op.get_bind()
    rls_enabled = _suspend_rls(bind, "retired_consent_records")
    _refuse_if_a_snapshot_would_be_lost(bind)
    op.rename_table("retired_consent_records", "ai_consents")
    for field in CHOICE_FIELDS:
        op.add_column("ai_consents", sa.Column(field, sa.Boolean(), nullable=False,
                                               server_default=sa.false()))
    table = sa.Table("ai_consents", sa.MetaData(), autoload_with=bind)
    for row in bind.execute(sa.select(table.c.id, table.c.retired_choices_audit)).mappings():
        audit = row["retired_choices_audit"] or {}
        bind.execute(table.update().where(table.c.id == row["id"]).values(
            **{field: bool(audit.get(field, False)) for field in CHOICE_FIELDS}))
    op.drop_column("ai_consents", "retired_choices_audit")
    if rls_enabled:
        bind.exec_driver_sql("ALTER TABLE ai_consents ENABLE ROW LEVEL SECURITY")
