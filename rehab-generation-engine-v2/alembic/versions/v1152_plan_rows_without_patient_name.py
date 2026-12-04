"""v1152: remove the plaintext patient name from stored plan rows (E5-1).

Until this build every approved plan copied `plan_metadata.patient_name` -- a value kept encrypted on
`users` -- in plaintext into `rehab_plans.ai_raw_response`. The writer now blanks it
(plan_writer._without_artifact); the row keeps `patient_id`, and no reader takes the name from it.
This revision rewrites the rows already stored. Irreversible by design: the name is not restored on
downgrade.

Revision ID: v1152_plan_rows_without_patient_name
Revises: v1151_generation_notices_without_patient_name
"""

import json

from sqlalchemy import text

from alembic import op

revision = "v1152_plan_rows_without_patient_name"
down_revision = "v1151_generation_notices_without_patient_name"
branch_labels = None
depends_on = None

_BATCH = 500


def _scrubbed(raw):
    value = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(value, dict):
        return None
    meta = value.get("plan_metadata")
    if not isinstance(meta, dict) or not meta.get("patient_name"):
        return None
    value["plan_metadata"] = {**meta, "patient_name": ""}
    return value


def upgrade() -> None:
    bind = op.get_bind()
    last_id = 0
    while True:
        rows = bind.execute(
            text(
                "SELECT id, ai_raw_response FROM rehab_plans "
                "WHERE id > :last AND ai_raw_response IS NOT NULL ORDER BY id LIMIT :n"
            ),
            {"last": last_id, "n": _BATCH},
        ).fetchall()
        if not rows:
            break
        for plan_id, raw in rows:
            value = _scrubbed(raw)
            if value is not None:
                bind.execute(
                    text("UPDATE rehab_plans SET ai_raw_response = :raw WHERE id = :id"),
                    {"raw": json.dumps(value, ensure_ascii=False), "id": plan_id},
                )
        last_id = rows[-1][0]


def downgrade() -> None:
    # The name is deliberately not restored.
    pass
