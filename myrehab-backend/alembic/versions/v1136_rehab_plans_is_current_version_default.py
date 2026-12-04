"""v1136 — the database agrees with the model about `rehab_plans.is_current_version`.

External review finding B3 (2026-09-18), FLOW-012 round 2.

`RehabPlan.is_current_version` is declared `Column(Boolean, default=True)`. That
default is applied by SQLAlchemy in Python, at INSERT, so it only exists for
writers that go through the ORM. Anything else — a raw INSERT that omits the
column, a data import, a repair script — lands NULL, and the model's stated
intent is silently not what the table does.

A NULL there is not harmless. `bool(None)` is false, so the patient-facing read
labelled such a plan a replaced version and refused to let the patient start it.
That read now resolves version truth over the patient-readable projection and
handles NULL correctly (`app/api/endpoints/plans.py`), which is what fixes the
existing rows. This migration closes the door on NEW ones by making the column
default match the model.

Deliberately NOT a backfill. Rewriting `is_current_version` on existing rows
would mean GUESSING which historical version a patient is on, and writing that
guess into clinical data where it cannot be distinguished from a clinician's
record. The read computes the same answer without the write, and stays correct
if the guess would have been wrong. Nothing about the plan-generation layer is
touched: `plan_writer` names this column explicitly in its INSERT, so the
default never applies to it.
"""

from alembic import op

revision = "v1136_rehab_plans_is_current_version_default"
down_revision = "v1135_specialty_change_request_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE rehab_plans ALTER COLUMN is_current_version SET DEFAULT true")


def downgrade() -> None:
    op.execute("ALTER TABLE rehab_plans ALTER COLUMN is_current_version DROP DEFAULT")
