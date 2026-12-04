"""Record why each physical provider request was made.

Owner rule (2026-09-29): LLM usage is a scarce resource and every external
call must have a demonstrable reason. plan_generation_calls recorded stage,
model, tokens, cache use and latency, but not the reason, so a repair or
recheck (or a technical retry) could only be explained by reconstructing the
job's gates. `call_reason` is PHI-free text written when the call is reserved.
"""
import sqlalchemy as sa
from alembic import op

revision = "v1144_plan_call_reason"
down_revision = "v1143_reviewed_exercise_text"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("plan_generation_calls", sa.Column("call_reason", sa.String(300), nullable=True))


def downgrade() -> None:
    op.drop_column("plan_generation_calls", "call_reason")
