"""v1216: retire the 9 non-exercise registry identities (F-04, owner decision 2026-10-09).

These canonical identities are patient education, diet or plan text, not
exercises, and generation offered them as exercises (`ExerciseLibrary.offerable`:
is_active AND approved). Measured on staging 2026-10-09 (read-only): all 9
active+approved, none in a live plan.

Retirement, not deletion: each row keeps its identity, text, approval status
and clinical values (none is edited), its `version` increments, `updated_by` /
`change_reason` name the decision, and one append-only `audit_logs` row records
it. The catalogue CSV keeps the identities as history;
data/registry-import/exercise_registry_retired.csv names them, and the deploy
integrity check requires them present and inactive.

The v1171 deactivation guard (trg_check_deactivation) refuses if any of them is
in a live plan; that failure is loud and intended: a patient's plan is never
changed silently. Re-running is a no-op (only active rows are updated).
Downgrade reactivates only rows this revision retired.
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "v1216_retire_non_exercise_registry_rows"
down_revision = "v1215_audit_logs_append_only"
branch_labels = None
depends_on = None

RETIRED_IDS = (
    "CP_PNE_EDUCATION_001",
    "CR_EXT_ANGINA_PLAN_001",
    "CR_EXT_MED_DIET_001",
    "CR_EXT_RISK_EDU_001",
    "CR_STERN_DRIVING_EDUCATION_001",
    "GER_SARC_PROTEIN_EDU_001",
    "STROKE_DIET_TEXT_001",
    "STROKE_FAMILY_EDU_001",
    "STROKE_PREVENTION_EDU_001",
)
MARK = "owner_decision:2026-10-09-F-04"
REASON = "F-04 owner decision 2026-10-09: not an exercise (education/diet/plan text); retired, history kept"


def upgrade() -> None:
    bind = op.get_bind()
    retired = bind.execute(
        sa.text(
            "UPDATE exercise_library SET is_active = false, version = COALESCE(version, 0) + 1, "
            "updated_by = :mark, change_reason = :reason "
            "WHERE exercise_id IN :ids AND is_active IS NOT FALSE RETURNING exercise_id"
        ).bindparams(sa.bindparam("ids", expanding=True)),
        {"ids": list(RETIRED_IDS), "mark": MARK, "reason": REASON},
    ).scalars().all()
    for exercise_id in sorted(retired):
        bind.execute(
            sa.text(
                "INSERT INTO audit_logs (timestamp, event_type, actor_role, resource_type, resource_id, action, detail, success) "
                "VALUES (CURRENT_TIMESTAMP, 'registry.exercise.retired', 'owner', 'exercise_library', :id, 'retire', :detail, 'true')"
            ),
            {"id": exercise_id, "detail": json.dumps({"decision": "F-04", "decided": "2026-10-09", "reason": REASON})},
        )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "UPDATE exercise_library SET is_active = true, version = COALESCE(version, 0) + 1, "
            "updated_by = 'v1216_downgrade', change_reason = 'v1216 downgrade' "
            "WHERE exercise_id IN :ids AND updated_by = :mark"
        ).bindparams(sa.bindparam("ids", expanding=True)),
        {"ids": list(RETIRED_IDS), "mark": MARK},
    )
