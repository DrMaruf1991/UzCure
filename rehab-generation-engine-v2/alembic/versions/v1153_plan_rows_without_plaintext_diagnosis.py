"""v1153: stored engine plan rows keep the diagnosis only in the encrypted column (E5-1 diagnosis, W6-e).

`rehab_plans.diagnosis` is EncryptedText. Every engine-written row (engine_version 'v2') also copied the
diagnosis in plaintext into `plan_text` ("<diagnosis> — <span>") and into
`ai_raw_response.plan_metadata.diagnosis_short`. The writer stores neither copy any more
(plan_writer._without_artifact, _short_plan_text); this revision rewrites the rows already stored.

Only the engine's own copy is removed, decided on the row itself with no decryption:
- `plan_text` that begins with "<diagnosis_short> — " loses that prefix (the span and any later MDT
  amendment stay); `plan_text` that is a cut of that prefix (the writer truncated at 2000 characters)
  becomes NULL; any other `plan_text` was written by a person and is left as it is.
- `plan_metadata.diagnosis_short` is blanked.
Data only, no schema change. Downgrade does not restore the plaintext copies (the encrypted column keeps
the diagnosis); it is a recorded no-op so the chain stays reversible.

Revision ID: v1153_plan_rows_without_plaintext_diagnosis
Revises: v1152_plan_rows_without_patient_name
"""

import json

from sqlalchemy import text

from alembic import op

revision = "v1153_plan_rows_without_plaintext_diagnosis"
down_revision = "v1152_plan_rows_without_patient_name"
branch_labels = None
depends_on = None

_BATCH = 500
_SEPARATOR = " — "


def scrubbed(plan_text, raw):
    """(plan_text, ai_raw_response) without the plaintext diagnosis copy, or None when nothing changes."""
    value = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(value, dict):
        return None
    meta = value.get("plan_metadata")
    diagnosis = meta.get("diagnosis_short") if isinstance(meta, dict) else None
    if not isinstance(diagnosis, str) or not diagnosis:
        return None
    value["plan_metadata"] = {**meta, "diagnosis_short": ""}
    prefix = diagnosis + _SEPARATOR
    if isinstance(plan_text, str):
        if plan_text.startswith(prefix):
            plan_text = plan_text[len(prefix):] or None
        elif prefix.startswith(plan_text):
            plan_text = None
    return plan_text, json.dumps(value, ensure_ascii=False)


def upgrade() -> None:
    bind = op.get_bind()
    last_id = 0
    while True:
        rows = bind.execute(
            text(
                "SELECT id, plan_text, ai_raw_response FROM rehab_plans "
                "WHERE id > :last AND engine_version = 'v2' AND ai_raw_response IS NOT NULL "
                "ORDER BY id LIMIT :n"
            ),
            {"last": last_id, "n": _BATCH},
        ).fetchall()
        if not rows:
            break
        for plan_id, plan_text, raw in rows:
            changed = scrubbed(plan_text, raw)
            if changed is not None:
                bind.execute(
                    text("UPDATE rehab_plans SET plan_text = :plan_text, ai_raw_response = :raw WHERE id = :id"),
                    {"plan_text": changed[0], "raw": changed[1], "id": plan_id},
                )
        last_id = rows[-1][0]


def downgrade() -> None:
    # The plaintext diagnosis copies are deliberately not restored: rehab_plans.diagnosis (encrypted) holds it.
    pass
