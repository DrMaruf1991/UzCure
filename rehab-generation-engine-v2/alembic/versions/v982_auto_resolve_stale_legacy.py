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

The non-active test reads v980's `legacy_dp_status`. v979 copies only alerts
whose patient HAS an active DoctorPatient and records no status, so its rows are
active; the first version read their missing key as "not active" and resolved
every recent v979 alert of a patient still under care (E5 v979-v982, corrected
2026-10-05).

Downgrade (E5, corrected 2026-10-05): restores exactly the rows this revision
resolved, to the status and read_at they had. The upgrade records both under
template_params.v982_auto_resolved. The first version un-resolved EVERY
alert_legacy row without a resolver, including alerts that were already
resolved in the legacy table (v979 copies is_resolved) and alerts a doctor
resolved since, and cleared their read_at. A database that ran the first
version has no record of which rows it touched; its downgrade leaves them
resolved rather than guess.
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
        COALESCE(template_params->>'legacy_dp_status', 'active') <> 'active'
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
               read_at = COALESCE(read_at, NOW()),
               template_params = template_params || jsonb_build_object(
                   'v982_auto_resolved',
                   jsonb_build_object('status', status, 'read_at', read_at)
               )
         WHERE {_RESOLUTION_PREDICATE}
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE notifications
           SET is_resolved = FALSE,
               resolved_at = NULL,
               status = template_params->'v982_auto_resolved'->>'status',
               read_at = (template_params->'v982_auto_resolved'->>'read_at')::timestamptz,
               template_params = template_params - 'v982_auto_resolved'
         WHERE reference_type = 'alert_legacy'
           AND template_params ? 'v982_auto_resolved'
           AND resolved_by IS NULL
        """
    )
