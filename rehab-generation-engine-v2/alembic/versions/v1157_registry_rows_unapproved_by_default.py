"""v1157: a registry row inserted without a status is pending review, not approved (UA-7, OM-67).

v832 added `exercise_library.approval_status` with server default 'approved', so a row inserted without
naming its status was stored as reviewed and reached the generation pool. The engine now offers only
`is_active AND approval_status = 'approved'` (ExerciseLibrary.offerable); this revision makes the stored
default say what an insert actually is: pending review.

Schema default only; no stored row changes (the host importer writes every row's status explicitly).
Downgrade restores the v832 default.

Revision ID: v1157_registry_rows_unapproved_by_default
Revises: v1156_registry_cyrillic_text_without_latin_prose
"""

import sqlalchemy as sa

from alembic import op

revision = "v1157_registry_rows_unapproved_by_default"
down_revision = "v1156_registry_cyrillic_text_without_latin_prose"
branch_labels = None
depends_on = None


def _set_default(value: str) -> None:
    with op.batch_alter_table("exercise_library") as batch:
        batch.alter_column(
            "approval_status",
            existing_type=sa.String(length=20),
            existing_nullable=True,
            server_default=sa.text(f"'{value}'"),
        )


def upgrade() -> None:
    _set_default("pending_review")


def downgrade() -> None:
    _set_default("approved")
