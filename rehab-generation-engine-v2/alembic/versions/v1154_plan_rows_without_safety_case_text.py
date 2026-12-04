"""v1154: stored engine plan rows drop the case-text keys of `__meta.safety` (C1-10).

Approval copied the job result's `__meta` into `rehab_plans.ai_raw_response` (plain JSON). Its
`safety` block carries five keys with case-derived or authored text (disclosure_provenance,
disclosed_absences, evidence_query_audit, evidence_need_routing, registry_names_rebound). The writer
no longer copies them (plan_writer.SAFETY_META_CASE_TEXT_KEYS); this revision removes them from the
rows already stored. The job keeps them encrypted. The key list is written out here (a migration does
not import live application code).

Data only. Downgrade does not restore the removed text (the job's encrypted result keeps it); it is a
recorded no-op so the chain stays reversible.

Revision ID: v1154_plan_rows_without_safety_case_text
Revises: v1153_plan_rows_without_plaintext_diagnosis
"""

import json

from sqlalchemy import text

from alembic import op

revision = "v1154_plan_rows_without_safety_case_text"
down_revision = "v1153_plan_rows_without_plaintext_diagnosis"
branch_labels = None
depends_on = None

_BATCH = 500
CASE_TEXT_KEYS = (
    "disclosure_provenance",
    "disclosed_absences",
    "evidence_query_audit",
    "evidence_need_routing",
    "registry_names_rebound",
)


def scrubbed(raw):
    """The stored payload without the case-text safety keys, or None when nothing changes."""
    value = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(value, dict):
        return None
    meta = value.get("__meta")
    safety = meta.get("safety") if isinstance(meta, dict) else None
    if not isinstance(safety, dict) or not any(key in safety for key in CASE_TEXT_KEYS):
        return None
    meta["safety"] = {k: v for k, v in safety.items() if k not in CASE_TEXT_KEYS}
    return json.dumps(value, ensure_ascii=False)


def upgrade() -> None:
    bind = op.get_bind()
    last_id = 0
    while True:
        rows = bind.execute(
            text(
                "SELECT id, ai_raw_response FROM rehab_plans "
                "WHERE id > :last AND engine_version = 'v2' AND ai_raw_response IS NOT NULL "
                "ORDER BY id LIMIT :n"
            ),
            {"last": last_id, "n": _BATCH},
        ).fetchall()
        if not rows:
            break
        for plan_id, raw in rows:
            value = scrubbed(raw)
            if value is not None:
                bind.execute(
                    text("UPDATE rehab_plans SET ai_raw_response = :raw WHERE id = :id"),
                    {"raw": value, "id": plan_id},
                )
        last_id = rows[-1][0]


def downgrade() -> None:
    # The case text is deliberately not restored; the job's encrypted result keeps it.
    pass
