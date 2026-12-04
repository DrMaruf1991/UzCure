"""Fence permission use after patient erasure; preserve existing clinical data."""

import importlib.util
from pathlib import Path
from alembic import op
import sqlalchemy as sa

revision = "v1198_permission_erasure_fence"
down_revision = "v1197_source_permissions"
branch_labels = None
depends_on = None


def frozen():
    path = Path(__file__).resolve().parents[1] / "frozen/permission_erasure_20261008.py"
    spec = importlib.util.spec_from_file_location("permission_erasure_v1198", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def previous():
    path = Path(__file__).resolve().parents[1] / "frozen/source_permission_20261008.py"
    spec = importlib.util.spec_from_file_location("permission_previous_v1197", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def upgrade():
    op.add_column("patients", sa.Column("source_permission_erased_at", sa.DateTime(timezone=True), nullable=True))
    frozen().apply_source_permission_policies(op.get_bind())


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        owner = bind.execute(sa.text("""SELECT c.relowner=r.oid OR r.rolsuper
            FROM pg_class c CROSS JOIN pg_roles r
            WHERE c.oid=to_regclass('patients') AND r.rolname=current_user""")).scalar()
        if not owner:
            raise RuntimeError("Patient erasure marker requires the migration owner")
        bind.execute(sa.text("LOCK TABLE patients IN ACCESS EXCLUSIVE MODE"))
        forced = bind.execute(sa.text("SELECT relforcerowsecurity FROM pg_class WHERE oid=to_regclass('patients')")).scalar_one()
        if forced:
            bind.execute(sa.text("ALTER TABLE patients NO FORCE ROW LEVEL SECURITY"))
        try:
            populated = bind.execute(sa.text("SELECT EXISTS(SELECT 1 FROM patients WHERE source_permission_erased_at IS NOT NULL)")).scalar_one()
        finally:
            if forced:
                bind.execute(sa.text("ALTER TABLE patients FORCE ROW LEVEL SECURITY"))
    else:
        populated = bind.execute(sa.text("SELECT count(*) FROM patients WHERE source_permission_erased_at IS NOT NULL")).scalar() > 0
    if populated:
        raise RuntimeError("Refusing to remove recorded patient erasure fences")
    previous().apply_source_permission_policies(bind)
    op.drop_column("patients", "source_permission_erased_at")
