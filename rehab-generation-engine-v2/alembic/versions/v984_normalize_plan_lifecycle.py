"""v984: Normalize rehab_plans lifecycle status + safety_verdict to canonical enums.

Backfill legacy synonyms to canonical values, then add CHECK constraints so future
writes are bounded by `app.domain.plan.lifecycle.PlanStatus` / `SafetyVerdict`.

Sinonim mapping (status):
  draft_auto         -> draft
  pending            -> draft
  awaiting_approval  -> validated
  pending_approval   -> validated
  awaiting_start     -> delivered
  delayed            -> active

Sinonim mapping (safety_verdict):
  BLOCK -> HARD_RESTRICT     (legacy deprecated value, never written by fortress v2)

The previous head referenced was v983_board_question_pearl_trilingual.

Reversible: downgrade drops the CHECK constraints. Backfill cannot be reversed
in a meaningful way — original sinonim distinctions are lost on purpose.
"""

from alembic import op


# revision identifiers, used by Alembic.
revision = "v984_normalize_plan_lifecycle"
down_revision = "v983_board_question_pearl_trilingual"
branch_labels = None
depends_on = None


CANONICAL_STATUSES = (
    "draft", "validated", "approved", "delivered", "active", "paused",
    "completed", "expired", "rejected", "blocked",
)
CANONICAL_VERDICTS = ("OK", "RESTRICT", "HARD_RESTRICT")


def upgrade() -> None:
    # ── status backfill ───────────────────────────────────────────────
    op.execute("""
        UPDATE rehab_plans SET status = 'draft'
         WHERE status IN ('draft_auto', 'pending');
    """)
    op.execute("""
        UPDATE rehab_plans SET status = 'validated'
         WHERE status IN ('awaiting_approval', 'pending_approval');
    """)
    op.execute("""
        UPDATE rehab_plans SET status = 'delivered'
         WHERE status = 'awaiting_start';
    """)
    op.execute("""
        UPDATE rehab_plans SET status = 'active'
         WHERE status = 'delayed';
    """)

    # Any remaining out-of-set values become 'draft' (defensive — unknown
    # vals would otherwise fail the CHECK constraint below).
    statuses_csv = ", ".join(f"'{s}'" for s in CANONICAL_STATUSES)
    op.execute(f"""
        UPDATE rehab_plans SET status = 'draft'
         WHERE status NOT IN ({statuses_csv});
    """)

    # ── safety_verdict backfill ───────────────────────────────────────
    op.execute("""
        UPDATE rehab_plans SET safety_verdict = 'HARD_RESTRICT'
         WHERE safety_verdict = 'BLOCK';
    """)
    # Normalize any case-drifted values then null out unknown ones (NULL is allowed).
    op.execute("""
        UPDATE rehab_plans SET safety_verdict = UPPER(safety_verdict)
         WHERE safety_verdict IS NOT NULL;
    """)
    verdicts_csv = ", ".join(f"'{v}'" for v in CANONICAL_VERDICTS)
    op.execute(f"""
        UPDATE rehab_plans SET safety_verdict = NULL
         WHERE safety_verdict IS NOT NULL
           AND safety_verdict NOT IN ({verdicts_csv});
    """)

    # ── CHECK constraints ─────────────────────────────────────────────
    # Add as NOT VALID first: the ADD takes a brief ACCESS EXCLUSIVE lock but
    # skips full-table validation, keeping the lock window short.  The
    # subsequent VALIDATE CONSTRAINT scans the table under the weaker SHARE
    # UPDATE EXCLUSIVE lock, allowing concurrent reads and writes.
    op.execute(
        f"ALTER TABLE rehab_plans ADD CONSTRAINT ck_rehab_plans_status_canonical "
        f"CHECK (status IN ({statuses_csv})) NOT VALID"
    )
    op.execute(
        "ALTER TABLE rehab_plans VALIDATE CONSTRAINT ck_rehab_plans_status_canonical"
    )

    op.execute(
        f"ALTER TABLE rehab_plans ADD CONSTRAINT ck_rehab_plans_safety_verdict_canonical "
        f"CHECK (safety_verdict IS NULL OR safety_verdict IN ({verdicts_csv})) NOT VALID"
    )
    op.execute(
        "ALTER TABLE rehab_plans VALIDATE CONSTRAINT ck_rehab_plans_safety_verdict_canonical"
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_rehab_plans_safety_verdict_canonical", "rehab_plans", type_="check"
    )
    op.drop_constraint(
        "ck_rehab_plans_status_canonical", "rehab_plans", type_="check"
    )
    # Data backfill is intentionally not reversed — original synonym
    # distinctions are gone for good.
