"""v1208: a clinic-scoped registration of a registry video is keyed (exercise, clinic).

exercise_library is one GLOBAL row per exercise; its single column
video_managed_object_id could only name one object, and v1207's registration put
a clinic-scoped object there, so one clinic's licence decided every other
clinic's availability ("already_registered" for all, readable by one). From here
the global column names only a public object; a clinic-scoped object is that
clinic's own row here (unique exercise_id + clinic_id), resolved only by it.

RLS (frozen media_registration_20261008, the v1202 permission contexts, as v1204):
read by the clinic's own verified catalogue principal or job consumer; insert by
its verified catalogue principal as itself; no update/delete policy. No row is
created or backfilled (no clinic-scoped registration exists: v1207 never ran on
a persistent database). Downgrade drops the table.

Revision ID: v1208_exercise_media_registrations
Revises: v1207_native_catalogue_registration
"""
import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "v1208_exercise_media_registrations"
down_revision = "v1207_native_catalogue_registration"
branch_labels = None
depends_on = None

TABLE = "exercise_media_registrations"


def _policies():
    path = Path(__file__).resolve().parents[1] / "frozen" / "media_registration_20261008.py"
    spec = importlib.util.spec_from_file_location("_v1208_media_registration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("exercise_id", sa.String(100), sa.ForeignKey("exercise_library.exercise_id"), nullable=False),
        sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("managed_object_id", sa.String(36), sa.ForeignKey("managed_media_objects.id"), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("exercise_id", "clinic_id", name="uq_exercise_media_registration_scope"),
        sa.CheckConstraint("clinic_id > 0", name="ck_exercise_media_registration_clinic"),
    )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for statement in _policies().registration_policy_sql():
            bind.execute(sa.text(statement))


def downgrade() -> None:
    bind = op.get_bind()
    # A registration is a clinic's record of a reviewed video under its own rights;
    # the table has no update or delete policy. Refuse rather than drop one.
    _history().refuse_if_present(bind, TABLE, "TRUE", "Clinic media registrations must be preserved; downgrade refused")
    if bind.dialect.name == "postgresql":
        for suffix in ("read", "insert"):
            bind.execute(sa.text(f"DROP POLICY IF EXISTS media_registration_{suffix} ON {TABLE}"))
    op.drop_table(TABLE)


def _history():
    """alembic/frozen/history_preservation_20261009.py, by path (DD-9)."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "frozen" / "history_preservation_20261009.py"
    spec = importlib.util.spec_from_file_location("_history_preservation_20261009", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
