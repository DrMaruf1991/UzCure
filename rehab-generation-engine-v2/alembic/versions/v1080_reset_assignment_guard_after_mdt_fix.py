"""Reset assignment telemetry after guarding the MDT patient search.

Revision ID: v1080_reset_assignment_guard_after_mdt_fix
Revises: v1079_real_subscription_tiers

WHY A RESET IS PART OF THE FIX, NOT HOUSEKEEPING

`assignment_guard_stats` accumulates: every flush ADDs to the shared row
(`unguarded = assignment_guard_stats.unguarded + EXCLUDED.unguarded`). The
counter therefore never falls, so a single unguarded statement leaves `/health`
reporting `status: degraded` and `ok: false` FOREVER -- long after the statement
that caused it stopped existing.

That is not merely untidy. It destroys the signal:

  * a permanently-degraded health endpoint is ignored within a week, which is
    exactly when the next real defect appears;
  * and while the total sits at 1, a NEW unguarded query taking it to 2 is
    indistinguishable from the old one at a glance. The detector that exists to
    catch the next occurrence would be masked by the last one.

The cause was removed in the preceding commit: `search_mdt_patients` filtered
doctor + clinic + the PATIENT's enrollment status and nothing about whether the
ASSIGNMENT was still live, so `ended` and `paused` assignments matched. It now
uses `active_assignment_filter`, the shared predicate. Verified live after
deploy: three authenticated doctor searches moved `observed` 52236 -> 52239
while `unguarded` stayed put, i.e. the statement now classifies as guarded.

Counters are operational telemetry, not clinical or business data, and cannot
be corrected by subtracting a guessed amount -- the same reasoning v1059 applied
when the classifier's SET-clause false positives were corrected. Reset once,
after the cause is gone, so subsequent health reflects only the fixed code.

If this reset ever runs while an unguarded statement still exists, the detector
simply re-reports it on the next flush. Resetting cannot hide a live defect; it
only clears the record of one already removed.
"""

import sqlalchemy as sa
from alembic import op

revision = "v1080_reset_assignment_guard_after_mdt_fix"
down_revision = "v1079_real_subscription_tiers"
branch_labels = None
depends_on = None

_TABLE = "assignment_guard_stats"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if _TABLE not in inspector.get_table_names():
        # Pre-migration environments and the SQLite test database never create
        # this table; a telemetry reset must not be a deploy gate.
        return

    # JSONB on Postgres only. SQLite (used by the fast test suite) has no such
    # type, and the column is plain JSON there.
    empty_samples = "CAST('[]' AS JSONB)" if bind.dialect.name == "postgresql" else "'[]'"
    now_fn = "now()" if bind.dialect.name == "postgresql" else "CURRENT_TIMESTAMP"

    bind.execute(
        sa.text(
            f"""
            UPDATE {_TABLE}
            SET observed = 0,
                guarded = 0,
                unguarded = 0,
                samples = {empty_samples},
                updated_at = {now_fn}
            WHERE id = 1
            """
        )
    )


def downgrade() -> None:
    # Operational counters cannot be reconstructed after a reset. Deliberate
    # no-op, matching v1059; no clinical or business data was removed.
    pass
