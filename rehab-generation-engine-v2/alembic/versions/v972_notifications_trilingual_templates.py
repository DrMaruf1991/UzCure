"""v972_notifications_trilingual_templates — template-driven trilingual notifications.

Backend used to emit `title`/`body` as English literals at the call site and
the patient endpoint hardcoded UZ chrome labels. Patients received mixed
English+UZ rows. This migration introduces a template-driven model:

- `notifications.template_key` + `notifications.template_params` carry the
  notification identity. The patient endpoint renders title/body in the
  patient's `preferred_language` at read time, push delivery uses the same
  resolution to localize FCM/APNS payload.

- `users.preferred_language` records the user's chrome language. NULL =
  fall back to `uz` (every clinic is Uzbek today). When the dashboard
  flips locale it should PATCH this so push notifications match in-app
  language.

Legacy rows without a `template_key` continue to render their stored
`title`/`body`; the renderer treats missing template_key as a literal.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "v972_notifications_trilingual_templates"
down_revision = "v971_patient_education_cards_trilingual_action_item"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notifications",
        sa.Column("template_key", sa.String(length=80), nullable=True),
    )
    op.add_column(
        "notifications",
        sa.Column(
            "template_params",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.create_index(
        "ix_notifications_template_key",
        "notifications",
        ["template_key"],
    )

    op.add_column(
        "users",
        sa.Column("preferred_language", sa.String(length=8), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "preferred_language")
    op.drop_index("ix_notifications_template_key", table_name="notifications")
    op.drop_column("notifications", "template_params")
    op.drop_column("notifications", "template_key")
