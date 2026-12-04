"""v1160: the call ledger states which logical call, which tier, why, and whether used (LM-21, OM-44, OM-46, C-C5).

plan_generation_calls recorded each physical request, but four facts an operator
needs to account for it were missing or held only inside the encrypted
provider_observation_json:

* logical_call         1 assess, 2 author, 3 verify (its batches, the repair and
                       the recheck): the explicit logical-call id of the three-call
                       contract; NULL for a stage outside it.
* fallback_reason      the outcome or error class of the earlier failed request of
                       the same stage that this request retries (it was only words
                       inside call_reason).
* requested_service_tier, served_service_tier
                       the tier asked for ("fast" or "default" when none was sent)
                       and the tier the provider reports serving; the Fast/Standard
                       decision was only in the encrypted observation.
* result_consumed      TRUE when the pipeline accepted the answer as its stage's
                       result, FALSE when it refused it (rejected_output), NULL when
                       there was no answer or no decision yet.

Plain, PHI-free values (stage numbers, enum words, exception class names).
Additive and nullable: existing rows stay NULL. Downgrade drops the columns.

Revision ID: v1160_plan_generation_call_ledger_facts
Revises: v1158_registry_canonical_names_follow_the_reviewed_source
"""

import sqlalchemy as sa

from alembic import op

revision = "v1160_plan_generation_call_ledger_facts"
down_revision = "v1158_registry_canonical_names_follow_the_reviewed_source"
branch_labels = None
depends_on = None

TABLE = "plan_generation_calls"
COLUMNS = (
    ("logical_call", sa.SmallInteger()),
    ("fallback_reason", sa.String(80)),
    ("requested_service_tier", sa.String(16)),
    ("served_service_tier", sa.String(16)),
    ("result_consumed", sa.Boolean()),
)


def upgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        for name, kind in COLUMNS:
            batch.add_column(sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        for name, _ in reversed(COLUMNS):
            batch.drop_column(name)
