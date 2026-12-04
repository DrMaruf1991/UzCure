"""v1218: the job's typed terminal outcome is a column, written with the result (ROOT-LEDGER S2).

Root. A technical stop and an incomplete draft are persisted `status='succeeded'` (the saved
draft the doctor completes), and the only statement of what the run reached was re-derived by
each reader from the encrypted result - or not at all. Staging 2026-10-11: job 61560468, a
provider quota stop, was announced "plan ready"; the job list (`GET /plans/jobs`) carried no
outcome; the timing reported `objective_met` true while `four_language_slo_met` was false.

Fix: `plan_generation_jobs.outcome` - completed_four_language | draft_incomplete |
stopped_technical - written by the success write in its fenced UPDATE
(application/generation_outcome.terminal_outcome) and read by every reader.

Backfill (idempotent: only settled rows whose outcome is NULL): each historical result is
decrypted with the frozen field encryption and typed by the frozen classifier
(alembic/frozen/generation_outcome_20261011.py); a result that cannot be decrypted or parsed
is draft_incomplete, never a completed plan. After the backfill no settled row is NULL; the
revision fails rather than leave one. PostgreSQL also gets the value CHECK.

Downgrade drops the column only after proving it holds nothing the stored result does not:
every row's outcome must equal the frozen classifier's reading of its result
(`_prove_outcome_is_a_projection`); otherwise it refuses.

Revision ID: v1218_plan_job_terminal_outcome
Revises: v1217_daily_log_clinic_follows_patient
"""

from __future__ import annotations

import json
import logging

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "v1218_plan_job_terminal_outcome"
down_revision = "v1217_daily_log_clinic_follows_patient"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

TABLE = "plan_generation_jobs"
CHECK = "ck_plan_generation_jobs_outcome"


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


def _decrypted(value, encryptor):
    if value is None:
        return None
    try:
        text = bytes(value).decode("utf-8") if isinstance(value, (bytes, bytearray, memoryview)) else str(value)
        return json.loads(encryptor.decrypt(text)) if text else None
    except Exception:  # noqa: BLE001 - an unreadable result is typed draft_incomplete
        return None


def backfill(bind) -> int:
    """Type every settled row that has no outcome. Returns rows written."""
    outcome = _frozen("generation_outcome_20261011")
    encryptor = _frozen("encryption_20261005").get_encryptor()
    settled = ", ".join(f"'{s}'" for s in outcome.SETTLED_STATUSES)
    rows = bind.execute(sa.text(
        f"SELECT id, result_json FROM {TABLE} WHERE outcome IS NULL AND status IN ({settled})"
    )).fetchall()
    for row in rows:
        typed = outcome.terminal_outcome(_decrypted(row.result_json, encryptor))
        bind.execute(sa.text(f"UPDATE {TABLE} SET outcome = :o WHERE id = :i AND outcome IS NULL"),
                     {"o": typed, "i": row.id})
    left = bind.execute(sa.text(
        f"SELECT count(*) FROM {TABLE} WHERE outcome IS NULL AND status IN ({settled})"
    )).scalar()
    if left:
        raise RuntimeError(f"v1218: {left} settled plan_generation_jobs rows still have no outcome")
    logger.info("v1218: typed %d historical plan_generation_jobs rows", len(rows))
    return len(rows)


def upgrade() -> None:
    bind = op.get_bind()
    if "outcome" not in {c["name"] for c in inspect(bind).get_columns(TABLE)}:
        op.add_column(TABLE, sa.Column("outcome", sa.String(length=32), nullable=True))
    if bind.dialect.name == "postgresql":
        # A system backfill: under the strict policy an unset clinic sees nothing.
        bind.execute(sa.text("SET LOCAL app.bypass_rls = 'on'"))
    backfill(bind)
    if bind.dialect.name == "postgresql":
        op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {CHECK}")
        op.execute(
            f"ALTER TABLE {TABLE} ADD CONSTRAINT {CHECK} CHECK (outcome IS NULL OR outcome IN "
            "('completed_four_language', 'draft_incomplete', 'stopped_technical'))"
        )


def _prove_outcome_is_a_projection(bind) -> None:
    outcome = _frozen("generation_outcome_20261011")
    encryptor = _frozen("encryption_20261005").get_encryptor()
    rows = bind.execute(sa.text(f"SELECT id, outcome, result_json FROM {TABLE} WHERE outcome IS NOT NULL"))
    differs = [r.id for r in rows if outcome.terminal_outcome(_decrypted(r.result_json, encryptor)) != r.outcome]
    if differs:
        raise RuntimeError(
            f"v1218 downgrade refused: {len(differs)} plan_generation_jobs outcomes are not "
            "recomputable from their stored result and would be lost"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if "outcome" not in {c["name"] for c in inspect(bind).get_columns(TABLE)}:
        return
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("SET LOCAL app.bypass_rls = 'on'"))
    _prove_outcome_is_a_projection(bind)
    if bind.dialect.name == "postgresql":
        op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {CHECK}")
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_column("outcome")
