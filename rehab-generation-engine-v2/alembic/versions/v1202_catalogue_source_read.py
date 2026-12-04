"""Clinic catalogue source reads without patient/job impersonation or writes."""

import importlib.util
from pathlib import Path

from alembic import op

revision = "v1202_catalogue_source_read"
down_revision = "v1201_managed_media_objects"
branch_labels = None
depends_on = None


def _policies(name):
    path = Path(__file__).resolve().parents[1] / "frozen" / name
    spec = importlib.util.spec_from_file_location("catalogue_permission_policies", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.apply_source_permission_policies(op.get_bind())


def upgrade():
    _policies("permission_catalogue_read_20261008.py")


def downgrade():
    # This revision stores no grants/usage and erases no history; downgrade
    # restores the preceding fences and removes only catalogue read admission.
    _policies("permission_case_use_20261008.py")
