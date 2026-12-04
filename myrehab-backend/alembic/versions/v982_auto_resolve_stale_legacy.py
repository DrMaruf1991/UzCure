"""v982_auto_resolve_stale_legacy — mark legacy backfill rows as resolved when stale.

Phase 11 follow-up. v979/v980 ported 1550 alerts → notifications, but most
were already-completed clinical events whose patient had since moved off
the doctor's roster (`legacy_dp_status='completed'`) or whose alert
predates the 30-day clinical-attention window. Leaving them unresolved
inflates the doctor inbox to 99+ on day one and buries fresh signals.

This migration is a one-shot data cleanup:
  - rows attached to a non-active DoctorPatient at backfill time → resolved
  - rows older than 30 days → resolved

Idempotent: the WHERE clause re-runs safely (already-resolved rows pass
through untouched). Resolver attribution stays empty (no `resolved_by`)
because no human took the action — the audit trail shows the migration
batch via `resolved_at` matching this deploy's timestamp.

Downgrade: clears resolution metadata on the same rows. Reverses the
auto-resolve so a re-run produces identical results.
"""
from alembic import op


revision = "v982_auto_resolve_stale_legacy"
down_revision = "v981_drop_alerts_table"
branch_labels = None
depends_on = None


_RESOLUTION_PREDICATE = """
    reference_type = 'alert_legacy'
    AND is_resolved = FALSE
    AND (
        template_params->>'legacy_dp_status' IS DISTINCT FROM 'active'
        OR created_at < (NOW() - INTERVAL '30 days')
    )
"""


def upgrade() -> None:
    op.execute(
        f"""
        UPDATE notifications
           SET is_resolved = TRUE,
               resolved_at = NOW(),
               status = 'read',
               read_at = COALESCE(read_at, NOW())
         WHERE {_RESOLUTION_PREDICATE}
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE notifications
           SET is_resolved = FALSE,
               resolved_at = NULL,
               status = 'queued',
               read_at = NULL
         WHERE reference_type = 'alert_legacy'
           AND resolved_by IS NULL
        """
    )
