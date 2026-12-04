"""v1170: the two in-flight UNIQUE indexes cover `approving` (HX D c2/d1).

Admission treats a job in `approving` as holding its patient and its request
(generation_episode.ACTIVE_EPISODE_JOB_STATUSES = queued, running, approving),
but `uq_plan_job_inflight_hash` (v1033) and `uq_plan_job_patient_single_flight`
(v1130) covered queued|running only. The database guard, "the final guard even
if an older writer ignores the advisory locks" (request_receipts), therefore
stopped protecting the moment a job entered `approving`: a second identical
generation, or a second generation for the same patient, could be inserted
beside an approval in flight.

Both indexes are rebuilt with the predicate of models/plan_generation_job
(ACTIVE_JOB_STATUSES). Rows that would violate the new predicate are NOT
changed silently: the upgrade refuses and names how many, so an operator
settles the approval first (an `approving` job lasts one approval transaction;
restart recovery finishes or releases a stuck one). As in v1130 the indexes are
built inside the migration's transaction, never CONCURRENTLY, behind a bounded
table lock on PostgreSQL.

Downgrade restores the v1033/v1130 predicates.

Revision ID: v1170_active_job_indexes_cover_approving
Revises: v1165_visibility_switch_defaults
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect, text

revision = "v1170_active_job_indexes_cover_approving"
down_revision = "v1165_visibility_switch_defaults"
branch_labels = None
depends_on = None

_TABLE = "plan_generation_jobs"
_ACTIVE = "status IN ('queued', 'running', 'approving')"
_PREVIOUS = "status IN ('queued', 'running')"
# (name, columns, extra predicate)
_INDEXES = (
    ("uq_plan_job_inflight_hash", ["doctor_id", "clinic_id", "request_hash"], ""),
    ("uq_plan_job_patient_single_flight", ["clinic_id", "patient_id"], " AND patient_id IS NOT NULL"),
)


def _violations(bind, columns: list[str], extra: str) -> int:
    keys = ", ".join(columns)
    return int(bind.execute(text(
        f"SELECT COUNT(*) FROM (SELECT {keys} FROM {_TABLE} WHERE {_ACTIVE}{extra} "
        f"GROUP BY {keys} HAVING COUNT(*) > 1) duplicated"
    )).scalar() or 0)


def _rebuild(predicate: str, *, check: bool) -> None:
    bind = op.get_bind()
    if _TABLE not in inspect(bind).get_table_names():
        return
    if bind.dialect.name == "postgresql":
        bind.execute(text("SET LOCAL lock_timeout = '5s'"))
        bind.execute(text(f"LOCK TABLE {_TABLE} IN SHARE ROW EXCLUSIVE MODE"))
    if check:
        for name, columns, extra in _INDEXES:
            found = _violations(bind, columns, extra)
            if found:
                raise RuntimeError(
                    f"v1170: {found} {name} key(s) hold more than one active job "
                    "(queued, running or approving); settle the approvals first"
                )
    present = {ix.get("name") for ix in inspect(bind).get_indexes(_TABLE)}
    for name, columns, extra in _INDEXES:
        if name in present:
            op.drop_index(name, table_name=_TABLE)
        op.create_index(
            name,
            _TABLE,
            columns,
            unique=True,
            postgresql_where=text(predicate + extra),
            sqlite_where=text(predicate + extra),
        )


def upgrade() -> None:
    _rebuild(_ACTIVE, check=True)


def downgrade() -> None:
    _rebuild(_PREVIOUS, check=False)
