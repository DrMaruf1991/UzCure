"""v985: Drop dead rehab_plans.protocol_status column.

`protocol_status` had zero runtime readers — plan lifecycle is governed solely by
the canonical `status` column (see `app.domain.plan.lifecycle.PlanStatus`,
v984). The column was a vestige of the pre-Sprint-3 dual-status sprawl.

The previous head referenced was v984_normalize_plan_lifecycle.

Reversible: downgrade re-adds the column with its original definition
(VARCHAR(20) DEFAULT 'draft'). Historical values are not restored — they carried
no meaning distinct from `status`.
"""

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision = "v985_drop_protocol_status"
down_revision = "v984_normalize_plan_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("rehab_plans", "protocol_status")


def downgrade() -> None:
    op.add_column(
        "rehab_plans",
        sa.Column(
            "protocol_status",
            sa.String(length=20),
            server_default="draft",
            nullable=True,
        ),
    )
