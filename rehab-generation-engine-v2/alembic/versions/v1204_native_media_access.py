"""Native metadata under the existing actual source-permission principal fences."""
from pathlib import Path
import importlib.util

from alembic import op
import sqlalchemy as sa

revision = 'v1204_native_media_access'
down_revision = 'v1203_native_media_binding'
branch_labels = None
depends_on = None


def _policies():
    path = Path(__file__).resolve().parents[1] / 'frozen/native_media_access_20261008.py'
    spec = importlib.util.spec_from_file_location('_v1204_native_access', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def upgrade():
    _policies().apply_native_media_policies(op.get_bind())


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name != 'postgresql':
        return
    table = 'managed_media_objects'
    owner = bind.execute(sa.text('SELECT c.relowner=r.oid FROM pg_class c CROSS JOIN pg_roles r '
                                 'WHERE c.oid=to_regclass(:table) AND r.rolname=current_user'), {'table': table}).scalar()
    if not owner:
        raise RuntimeError('Owning migration role required to preserve native media access')
    bind.execute(sa.text(f'LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE'))
    bind.execute(sa.text(f'ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY'))
    try:
        if bind.execute(sa.text(f'SELECT 1 FROM {table} LIMIT 1')).first() is not None:
            raise RuntimeError('Native media access and history must be preserved')
    finally:
        bind.execute(sa.text(f'ALTER TABLE {table} FORCE ROW LEVEL SECURITY'))
    _policies().drop_native_media_policies(bind)
