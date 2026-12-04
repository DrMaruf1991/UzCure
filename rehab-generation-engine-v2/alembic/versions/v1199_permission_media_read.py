"""Read-only current permission access for exact published media recipients."""

import importlib.util
from pathlib import Path

from alembic import op

revision = "v1199_permission_media_read"
down_revision = "v1198_permission_erasure_fence"
branch_labels = None
depends_on = None


def _policies(name):
    path = Path(__file__).resolve().parents[1] / "frozen" / name
    spec = importlib.util.spec_from_file_location("permission_media_policies", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.apply_source_permission_policies(op.get_bind())


def upgrade():
    _policies("permission_media_read_20261008.py")


def downgrade():
    # Only remove added read authority. All records and erasure fences survive.
    _policies("permission_erasure_20261008.py")
