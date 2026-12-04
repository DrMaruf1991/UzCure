"""Separate native transport identity from original clinically reviewed source.

Additive representation only. Native objects retain their preceding default-deny
policies; this migration does not confer registration or playback authority.
"""

from alembic import op
import sqlalchemy as sa

revision = "v1203_native_media_binding"
down_revision = "v1202_catalogue_source_read"
branch_labels = None
depends_on = None

CONSTRAINT = "ck_plan_media_storage_representation"
REPRESENTATION = (
    "(storage_kind='encrypted_inline' AND content_base64 IS NOT NULL "
    "AND managed_object_id IS NULL AND patient_id IS NOT NULL "
    "AND registry_exercise_id IS NULL AND registry_content_review IS NULL) OR "
    "(storage_kind='native' AND content_base64 IS NULL AND managed_object_id IS NOT NULL "
    "AND registry_exercise_id IS NOT NULL AND registry_content_review IS NOT NULL "
    "AND substr(trim(CAST(registry_content_review AS TEXT)),1,1)='{')"
)


def upgrade():
    with op.batch_alter_table("exercise_library") as batch:
        batch.add_column(sa.Column("video_managed_object_id", sa.String(36)))
        batch.create_foreign_key("fk_registry_native_object", "managed_media_objects",
                                 ["video_managed_object_id"], ["id"])
    with op.batch_alter_table("plan_generation_media") as batch:
        batch.add_column(sa.Column("storage_kind", sa.String(20), nullable=False,
                                   server_default="encrypted_inline"))
        batch.add_column(sa.Column("managed_object_id", sa.String(36)))
        batch.add_column(sa.Column("registry_exercise_id", sa.String(100)))
        batch.add_column(sa.Column("registry_content_review", sa.JSON(none_as_null=True)))
        batch.alter_column("patient_id", existing_type=sa.Integer(), nullable=True)
        batch.alter_column("content_base64", existing_type=sa.Text(), nullable=True)
        batch.create_foreign_key("fk_plan_media_native_object", "managed_media_objects",
                                 ["managed_object_id"], ["id"])
        batch.create_foreign_key("fk_plan_media_registry_exercise", "exercise_library",
                                 ["registry_exercise_id"], ["exercise_id"])
        batch.create_check_constraint(CONSTRAINT, REPRESENTATION)


def _prove_no_native_bindings(bind):
    tables = ("exercise_library", "plan_generation_media")
    postgres = bind.dialect.name == "postgresql"
    forced = []
    if postgres:
        for table in tables:
            owner = bind.execute(sa.text(
                "SELECT c.relowner=r.oid FROM pg_class c CROSS JOIN pg_roles r "
                "WHERE c.oid=to_regclass(:table) AND r.rolname=current_user"
            ), {"table": table}).scalar()
            if not owner:
                raise RuntimeError("Owning migration role required to preserve native bindings")
        bind.execute(sa.text("LOCK TABLE exercise_library, plan_generation_media "
                             "IN ACCESS EXCLUSIVE MODE"))
    try:
        if postgres:
            for table in tables:
                if bind.execute(sa.text(
                    "SELECT relforcerowsecurity FROM pg_class WHERE oid=to_regclass(:table)"
                ), {"table": table}).scalar():
                    bind.execute(sa.text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
                    forced.append(table)
        retained = bind.execute(sa.text(
            "SELECT 1 FROM exercise_library WHERE video_managed_object_id IS NOT NULL LIMIT 1"
        )).first() is not None
        retained = retained or bind.execute(sa.text(
            "SELECT 1 FROM plan_generation_media WHERE storage_kind <> 'encrypted_inline' "
            "OR managed_object_id IS NOT NULL OR registry_exercise_id IS NOT NULL "
            "OR registry_content_review IS NOT NULL OR patient_id IS NULL "
            "OR content_base64 IS NULL LIMIT 1"
        )).first() is not None
    finally:
        for table in reversed(forced):
            bind.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
    if retained:
        raise RuntimeError("Native media binding history must be preserved before downgrade")


def downgrade():
    _prove_no_native_bindings(op.get_bind())
    with op.batch_alter_table("plan_generation_media") as batch:
        batch.drop_constraint(CONSTRAINT, type_="check")
        batch.drop_constraint("fk_plan_media_registry_exercise", type_="foreignkey")
        batch.drop_constraint("fk_plan_media_native_object", type_="foreignkey")
        batch.alter_column("patient_id", existing_type=sa.Integer(), nullable=False)
        batch.alter_column("content_base64", existing_type=sa.Text(), nullable=False)
        for column in ("registry_content_review", "registry_exercise_id",
                       "managed_object_id", "storage_kind"):
            batch.drop_column(column)
    with op.batch_alter_table("exercise_library") as batch:
        batch.drop_constraint("fk_registry_native_object", type_="foreignkey")
        batch.drop_column("video_managed_object_id")
