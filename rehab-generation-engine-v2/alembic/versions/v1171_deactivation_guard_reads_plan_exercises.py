"""v1171: the exercise-deactivation guard reads the table plans actually use (DD-8).

v610 installed `trg_check_deactivation` on exercise_library: an exercise used
by a plan generated in the last 90 days may not be deactivated. Its function
checks `plan_item_evidence` joined to `evidence_ledger`, which only the legacy
evidence_ledger_service writes (0 rows live). Every engine plan stores its
exercises in `plan_exercises` (plan_writer), so a registry row in use by a
patient's plan could be deactivated freely.

The function now refuses while the exercise is in a LIVE plan: a
`plan_exercises` row (not itself deactivated) of a `rehab_plans` row whose
status is one a patient follows (approved, delivered, active, paused; the
canonical set is ck_rehab_plans_status_canonical). A plan's lifecycle, not a
90-day clock, says whether a patient still follows it.

PostgreSQL only (plpgsql), as v610. Downgrade restores the v610 function body.

Revision ID: v1171_deactivation_guard_reads_plan_exercises
Revises: v1170_active_job_indexes_cover_approving
"""

from __future__ import annotations

from alembic import op

revision = "v1171_deactivation_guard_reads_plan_exercises"
down_revision = "v1170_active_job_indexes_cover_approving"
branch_labels = None
depends_on = None

# Statuses of a plan a patient follows. Pre-approval (draft, validated) and
# ended plans (completed, expired, rejected, blocked) do not hold an exercise.
LIVE_PLAN_STATUSES = ("approved", "delivered", "active", "paused")

_LIVE = ", ".join(f"'{status}'" for status in LIVE_PLAN_STATUSES)

GUARD_FUNCTION = f"""
CREATE OR REPLACE FUNCTION check_deactivation() RETURNS TRIGGER AS $$
BEGIN
    IF NEW.is_active = false AND OLD.is_active = true THEN
        IF EXISTS (SELECT 1 FROM plan_exercises pe
                   JOIN rehab_plans rp ON rp.id = pe.plan_id
                   WHERE pe.exercise_id = OLD.exercise_id
                   AND pe.is_active IS NOT FALSE
                   AND rp.status IN ({_LIVE})) THEN
            RAISE EXCEPTION 'Cannot deactivate: exercise % is in a live plan.', OLD.exercise_id;
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

V610_FUNCTION = """
CREATE OR REPLACE FUNCTION check_deactivation() RETURNS TRIGGER AS $$
BEGIN
    IF NEW.is_active = false AND OLD.is_active = true THEN
        IF EXISTS (SELECT 1 FROM plan_item_evidence pie
                   JOIN evidence_ledger el ON pie.plan_id = el.plan_id
                   WHERE pie.exercise_id = OLD.exercise_id
                   AND el.generated_at > NOW() - INTERVAL '90 days') THEN
            RAISE EXCEPTION 'Cannot deactivate: exercise in active plans (<90d).';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

_TRIGGER = """
DROP TRIGGER IF EXISTS trg_check_deactivation ON exercise_library;
CREATE TRIGGER trg_check_deactivation BEFORE UPDATE ON exercise_library
FOR EACH ROW EXECUTE FUNCTION check_deactivation();
"""


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(GUARD_FUNCTION)
    op.execute(_TRIGGER)


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(V610_FUNCTION)
    op.execute(_TRIGGER)
