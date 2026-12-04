"""The one access flag the Family access screen offers that had no column.

Revision ID: v1104_caregiver_labs_permission
Revises: v1103_patient_settings_reminder_prefs

"Family access" ("Qamrov") lists five things a family member may see. Four map
onto existing `caregiver_links` booleans; "See your test results" mapped onto
nothing. There is no lab flag on the link, and `patient_labs._check_patient_access`
denies the caregiver role outright, so the row would have been a switch wired to
neither a column nor a read path.

DEFAULT IS FALSE, UNLIKE EVERY OTHER FLAG ON THIS TABLE
-------------------------------------------------------
The existing flags default TRUE because they describe access caregivers already
had when the column was introduced. This one grants access nobody has today:
lab results are the most identifying clinical data in the record, and a
migration must not hand every existing family member a patient's bloodwork on
the strength of a link that patient granted for exercise reminders.

FALSE also makes the screen honest on first open — the toggle reads off, and
turning it on is an act the patient performs, which is the consent the row
represents.

NOT NULL with a server_default, so no table rewrite and no NULL third state:
the flag is the toggle.
"""

from alembic import op
import sqlalchemy as sa


revision = "v1104_caregiver_labs_permission"
down_revision = "v1103_patient_settings_reminder_prefs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "caregiver_links",
        sa.Column(
            "can_view_labs",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("caregiver_links", "can_view_labs")
