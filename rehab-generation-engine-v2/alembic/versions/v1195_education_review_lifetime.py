"""An education review lives no longer than the job and plan it attests to.

v1192 gave patient_education_reviews foreign keys to plan_generation_jobs and
rehab_plans with no delete rule. A review is authority over exactly that job
revision and plan (patient_education_authority re-checks both), so it means
nothing once either is gone; but the schema kept it, and blocked the delete:
measured on the migrated schema, GDPR erasure of a patient with a reviewed card
left plan_generation_jobs and rehab_plans un-erased, and the retention sweep
failed with patient_education_reviews_job_id_fkey for any reviewed job.
"""
from alembic import op
import sqlalchemy as sa

revision = "v1195_education_review_lifetime"
down_revision = "v1194_job_status_index"
branch_labels = None
depends_on = None

TABLE = "patient_education_reviews"
REFERENCES = (("job_id", "plan_generation_jobs"), ("plan_id", "rehab_plans"))


def _foreign_key(column, referred):
    for fk in sa.inspect(op.get_bind()).get_foreign_keys(TABLE):
        if fk["constrained_columns"] == [column] and fk["referred_table"] == referred:
            return fk
    raise RuntimeError(f"{TABLE}.{column} has no foreign key to {referred}")


def _replace(ondelete):
    for column, referred in REFERENCES:
        fk = _foreign_key(column, referred)
        op.drop_constraint(fk["name"], TABLE, type_="foreignkey")
        op.create_foreign_key(fk["name"], TABLE, referred, [column], ["id"], ondelete=ondelete)


def upgrade():
    _replace("CASCADE")


def downgrade():
    _replace(None)
