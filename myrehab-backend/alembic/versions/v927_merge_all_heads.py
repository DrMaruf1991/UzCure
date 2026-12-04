"""v927: Merge all open heads into single linear chain

Merges all 18 open heads detected on 2026-04-27.

Revision ID: v927_merge_heads
Create Date: 2026-04-27
"""

revision = 'v927_merge_heads'
down_revision = ('50b760c6da07', 'fix6_monitoring_val', 'v082_certifications', 'v098_med11_audit_logs', 'v105_phase4_validation', 'v106_multi_tenancy', 'v700_catchup_32_tables', 'v709_monitoring_tables', 'v716_rehab_ddi_impact', 'v801_missing_tables', 'v802_merge_v717_v801_heads', 'v810_missing_plan_cols', 'v811_daily_tasks_guard', 'v832_exercise_schema_parity', 'v834_idx_audit_evidence_ledger', 'v836_mdt_meeting_invites', 'v839_edu_registry_array_guard', 'v921_drop_hardcoded_determin', 'v926_edu_columns')
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
