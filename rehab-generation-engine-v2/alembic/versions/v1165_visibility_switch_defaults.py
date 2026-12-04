"""v1165: plan_visibility_rules display switches get server defaults; stored NULLs take them (OM-86 / E5-13).

v817 added show_today, show_rest_days, phase_unlock_mode, require_doctor_approval,
auto_lock_on_red_flag and is_locked with `ADD COLUMN` and no default. The model declares Python-side
defaults that apply to ORM inserts only, so every raw-SQL writer (the engine's approve write among
them) stored NULL in all six; a NULL show_rest_days reads as false and hid the patient's rest days.

Upgrade backfills each NULL with the model's declared default (a NULL was never a decision: no
writer chose it) and, on PostgreSQL, sets the same server default so no writer can store NULL again.
Downgrade drops the six server defaults; the backfilled values stay, because there is no record of
which rows were NULL and NULL was not a chosen state.

Revision ID: v1165_visibility_switch_defaults
Revises: v1160_plan_generation_call_ledger_facts
"""

from __future__ import annotations

from sqlalchemy import text

from alembic import op

revision = "v1165_visibility_switch_defaults"
down_revision = "v1160_plan_generation_call_ledger_facts"
branch_labels = None
depends_on = None

# The model's declared defaults (app/models/plan_visibility.py), as SQL literals.
SWITCH_DEFAULTS: dict[str, str] = {
    "show_today": "true",
    "show_rest_days": "true",
    "phase_unlock_mode": "'doctor_gate'",
    "require_doctor_approval": "true",
    "auto_lock_on_red_flag": "true",
    "is_locked": "false",
}


def upgrade() -> None:
    bind = op.get_bind()
    for column, literal in SWITCH_DEFAULTS.items():
        bind.execute(text(f"UPDATE plan_visibility_rules SET {column} = {literal} WHERE {column} IS NULL"))
    if bind.dialect.name == "postgresql":
        for column, literal in SWITCH_DEFAULTS.items():
            bind.execute(text(f"ALTER TABLE plan_visibility_rules ALTER COLUMN {column} SET DEFAULT {literal}"))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for column in SWITCH_DEFAULTS:
            bind.execute(text(f"ALTER TABLE plan_visibility_rules ALTER COLUMN {column} DROP DEFAULT"))
