"""Controlled catalogue registration of managed native objects (RLS insert policy only).

The verified clinic catalogue principal may register the managed object for a
registry video it is about to review, after the registration unit of work
(app/features/plan_generation/infrastructure/catalogue_media.py) evaluated
current source storage rights for the exact bytes. No data is created or
backfilled here. Linearized 2026-10-08 (was v1206 off v1204, a third head):
v1204 -> v1205_daily_log_reviews -> v1206_rows_name_their_build -> v1207.
"""
from pathlib import Path
import importlib.util

from alembic import op
import sqlalchemy as sa

revision = 'v1207_native_catalogue_registration'
down_revision = 'v1206_rows_name_their_build'
branch_labels = None
depends_on = None


def _policies():
    path = Path(__file__).resolve().parents[1] / 'frozen/native_catalogue_registration_20261008.py'
    spec = importlib.util.spec_from_file_location('_v1207_native_catalogue_registration', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def upgrade():
    _policies().apply_native_media_policies(op.get_bind())


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name != 'postgresql':
        return
    # Registered objects and their history stay; only new catalogue registration stops.
    bind.execute(sa.text('DROP POLICY IF EXISTS native_identity_catalogue_insert ON managed_media_objects'))
