"""Preserve real unlinked-case source use under the existing clinical fences."""

import importlib.util
from pathlib import Path

from alembic import op
import sqlalchemy as sa

revision = "v1200_case_source_permissions"
down_revision = "v1199_permission_media_read"
branch_labels = None
depends_on = None

TABLES = (
    "source_permission_resources", "source_permission_grants",
    "source_permission_revisions", "source_permission_events",
    "source_permission_usage", "source_permission_dependencies",
)


def _policies(name):
    path = Path(__file__).resolve().parents[1] / "frozen" / name
    spec = importlib.util.spec_from_file_location("case_permission_policies", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.apply_source_permission_policies(op.get_bind())


def _nullable(value):
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("source_permission_usage") as batch:
            batch.alter_column("patient_id", existing_type=sa.Integer(), nullable=value)
    else:
        op.alter_column("source_permission_usage", "patient_id",
                        existing_type=sa.Integer(), nullable=value)


def upgrade():
    _nullable(True)
    _policies("permission_case_use_20261008.py")


def _prove_no_case_history(bind):
    # An RLS-filtered empty result is not proof that authority can be removed.
    # Require the actual table owner and serialize all permission writers.
    postgres = bind.dialect.name == "postgresql"
    if postgres:
        for table in TABLES:
            trusted = bind.execute(sa.text("""SELECT c.relowner=r.oid
                FROM pg_class c CROSS JOIN pg_roles r
                WHERE c.oid=to_regclass(:table) AND r.rolname=current_user"""),
                {"table": table}).scalar()
            if not trusted:
                raise RuntimeError("Owning migration role required to preserve case authority history")
        bind.execute(sa.text("LOCK TABLE " + ", ".join(TABLES) + " IN ACCESS EXCLUSIVE MODE"))
    for table in ("source_permission_usage", "source_permission_revisions"):
        forced = postgres and bind.execute(sa.text(
            "SELECT relforcerowsecurity FROM pg_class WHERE oid=to_regclass(:table)"
        ), {"table": table}).scalar()
        try:
            if forced:
                bind.execute(sa.text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
            if table == "source_permission_usage":
                retained = bind.execute(sa.text(
                    "SELECT 1 FROM source_permission_usage WHERE patient_id IS NULL LIMIT 1"
                )).first() is not None
            elif postgres:
                retained = bind.execute(sa.text("""SELECT 1 FROM source_permission_revisions
                    WHERE (CAST(snapshot AS jsonb) -> 'obligations' -> 'allowed_use_scopes')
                        @> CAST('["case"]' AS jsonb) LIMIT 1""")).first() is not None
            else:
                revisions = sa.table(table, sa.column("snapshot", sa.JSON()))
                retained = any(
                    "case" in snapshot.get("obligations", {}).get("allowed_use_scopes", [])
                    for snapshot in bind.execute(sa.select(revisions.c.snapshot)).scalars()
                )
        finally:
            if forced:
                bind.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
        if retained:
            raise RuntimeError("Case authority and usage history must be preserved before downgrade")


def downgrade():
    _prove_no_case_history(op.get_bind())
    _nullable(False)
    _policies("permission_media_read_20261008.py")
