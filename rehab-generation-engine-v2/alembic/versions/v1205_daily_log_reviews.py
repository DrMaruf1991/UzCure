"""v1205: daily_log_reviews -- a check-in's clinician reviews and their notice outcome.

RC-029. A check-in escalation (pain above the patient's own plan threshold, a
score that cannot be judged because no threshold is recorded, or an explicit
patient concern) raised a care-team notice whose outcome lived only in the HTTP
response of that request; every later read reported an invented or unknown
state, and a later same-day check-in overwrote the pain value the review was
caused by. One row per (daily_log, review_code) keeps the triggering value and
time and the notice outcome, written in the same transaction as the notice.

RLS: patient-care scope (frozen here; app/db/rls.py RLS_PATIENT_CARE_SCOPED_TABLES
holds the same SQL, tests/unit/test_daily_log_reviews_policy_is_frozen.py keeps
them equal). Within the clinic a row is visible to, and writable by, only the
patient themself and a doctor actively assigned to them. No backfill: past
outcomes were never recorded, and the projection reports such days as
"not recorded", never as notified or not.

Revision ID: v1205_daily_log_reviews
Revises: v1204_native_media_access
Create Date: 2026-10-08
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "v1205_daily_log_reviews"
down_revision = "v1204_native_media_access"
branch_labels = None
depends_on = None

TABLE = "daily_log_reviews"
POLICY = f"{TABLE}_patient_care_scope"


def _frozen(name):
    """A helper frozen in alembic/frozen (DD-9): never the live application module."""
    import importlib.util
    import sys
    from pathlib import Path

    key = f"alembic_frozen_{name}"
    if key not in sys.modules:
        path = Path(__file__).resolve().parents[1] / "frozen" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


def policy_sql(*, strict: bool) -> list[str]:
    """The patient-care policy DDL, frozen at this revision."""
    setting = "NULLIF(current_setting('app.clinic_id', true), '')"
    user = "NULLIF(current_setting('app.user_id', true), '')"
    scoped = (
        f"{TABLE}.patient_id IN (SELECT id FROM patients WHERE patients.clinic_id = {setting}::int) "
        f"AND {user} IS NOT NULL AND ("
        f"EXISTS (SELECT 1 FROM patients p_self WHERE p_self.id = {TABLE}.patient_id "
        f"AND p_self.user_id = {user}::int) "
        f"OR EXISTS (SELECT 1 FROM doctor_patient dp_care WHERE dp_care.patient_id = {TABLE}.patient_id "
        f"AND dp_care.doctor_id = {user}::int AND dp_care.clinic_id = {setting}::int "
        "AND dp_care.status = 'active' AND dp_care.episode_ended_at IS NULL))"
    )
    if strict:
        cond = (
            "current_setting('app.bypass_rls', true) = 'on' "
            f"OR ({setting} IS NOT NULL AND {scoped})"
        )
    else:
        cond = f"{setting} IS NULL OR ({scoped})"
    return [
        f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY",
        f"DROP POLICY IF EXISTS {POLICY} ON {TABLE}",
        f"CREATE POLICY {POLICY} ON {TABLE} FOR ALL USING ({cond}) WITH CHECK ({cond})",
    ]


def upgrade() -> None:
    if TABLE in inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "daily_log_id",
            sa.Integer(),
            sa.ForeignKey("daily_logs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("review_code", sa.String(60), nullable=False),
        sa.Column("trigger_pain_score", sa.Integer(), nullable=True),
        sa.Column("triggered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("notice_status", sa.String(30), nullable=True),
        sa.Column("notice_channel", sa.String(40), nullable=True),
        sa.Column("notice_recorded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("daily_log_id", "review_code", name="uq_daily_log_reviews_log_code"),
    )
    op.create_index("ix_daily_log_reviews_id", TABLE, ["id"])
    op.create_index("ix_daily_log_reviews_daily_log_id", TABLE, ["daily_log_id"])
    op.create_index("ix_daily_log_reviews_patient_id", TABLE, ["patient_id"])
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for statement in policy_sql(strict=_frozen("rls_20261005").strict_rls_enabled()):
            bind.execute(sa.text(statement))


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE not in inspect(bind).get_table_names():
        return
    # Each row is a clinician-review item and its notice outcome (owner, 2026-10-08:
    # a review item is durable). Counted as the owner with FORCE RLS lifted.
    _history().refuse_if_present(bind, TABLE, "TRUE", "Clinician review history must be preserved; downgrade refused")
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text(f"DROP POLICY IF EXISTS {POLICY} ON {TABLE}"))
    op.drop_index("ix_daily_log_reviews_patient_id", table_name=TABLE)
    op.drop_index("ix_daily_log_reviews_daily_log_id", table_name=TABLE)
    op.drop_index("ix_daily_log_reviews_id", table_name=TABLE)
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
