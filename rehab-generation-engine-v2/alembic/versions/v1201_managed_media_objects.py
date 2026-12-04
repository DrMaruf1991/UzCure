"""Private immutable native byte identity; default deny, no playback authority."""

from alembic import op
import sqlalchemy as sa

revision = "v1201_managed_media_objects"
down_revision = "v1200_case_source_permissions"
branch_labels = None
depends_on = None
TABLE = "managed_media_objects"

GUARDS = """
CREATE FUNCTION guard_managed_media_object_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Native media object identity must be preserved' USING ERRCODE='23514';
END $$;
CREATE FUNCTION validate_managed_media_object_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF CAST(CAST(NEW.id AS uuid) AS text) <> NEW.id
       OR NEW.content_sha256 !~ '^[0-9a-f]{64}$'
       OR NEW.source_uri_sha256 !~ '^[0-9a-f]{64}$'
       OR length(trim(NEW.resource_version)) = 0
       OR NEW.storage_key <> 'objects/' || replace(NEW.id,'-','') || '/' || NEW.content_sha256 || '.bin'
       OR json_typeof(NEW.chunk_sha256) <> 'array'
       OR json_array_length(NEW.chunk_sha256) <> (NEW.content_size + NEW.chunk_bytes - 1) / NEW.chunk_bytes
       OR EXISTS (SELECT 1 FROM json_array_elements(NEW.chunk_sha256) AS entry(value)
           WHERE json_typeof(entry.value) IS DISTINCT FROM 'string'
              OR (entry.value #>> '{}') !~ '^[0-9a-f]{64}$')
       OR NOT EXISTS (SELECT 1 FROM source_permission_resources r
           WHERE r.id=NEW.permission_resource_id
             AND r.scope_key=NEW.scope_key AND r.clinic_id IS NOT DISTINCT FROM NEW.clinic_id
             AND r.resource_version=NEW.resource_version AND r.source_uri_sha256=NEW.source_uri_sha256
             AND (r.content_sha256 IS NULL OR r.content_sha256=NEW.content_sha256)) THEN
        RAISE EXCEPTION 'Native media resource or byte identity differs' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
"""


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("scope_key", sa.String(40), nullable=False),
        sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id")),
        sa.Column("permission_resource_id", sa.String(36), sa.ForeignKey("source_permission_resources.id"), nullable=False),
        sa.Column("resource_version", sa.String(200), nullable=False),
        sa.Column("source_uri_sha256", sa.String(64), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("content_size", sa.BigInteger(), nullable=False),
        sa.Column("content_type", sa.String(40), nullable=False),
        sa.Column("storage_key", sa.String(160), nullable=False),
        sa.Column("chunk_bytes", sa.Integer(), nullable=False),
        sa.Column("chunk_sha256", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id")),
        sa.Column("worker_id", sa.String(64)),
        sa.Column("worker_attempt", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("storage_key", name="uq_managed_media_storage_key"),
        sa.CheckConstraint("(scope_key='public' AND clinic_id IS NULL) OR "
                           "(clinic_id IS NOT NULL AND clinic_id>0 AND scope_key='clinic:' || CAST(clinic_id AS VARCHAR))",
                           name="ck_managed_media_scope"),
        sa.CheckConstraint("content_size>0 AND chunk_bytes=1048576", name="ck_managed_media_size"),
        sa.CheckConstraint("content_type IN ('video/mp4','video/webm')", name="ck_managed_media_type"),
        sa.CheckConstraint("(created_by IS NOT NULL AND worker_id IS NULL AND worker_attempt IS NULL) OR "
                           "(created_by IS NULL AND worker_id IS NOT NULL AND worker_attempt IS NOT NULL "
                           "AND worker_attempt>0 AND length(trim(worker_id))>0)", name="ck_managed_media_actor"),
    )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text(GUARDS))
        bind.execute(sa.text(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY"))
        # No policy: not even an administrative read is silently admitted.
        for operation in ("UPDATE", "DELETE"):
            bind.execute(sa.text(f"CREATE TRIGGER managed_media_no_{operation.lower()} "
                                 f"BEFORE {operation} ON {TABLE} FOR EACH ROW "
                                 "EXECUTE FUNCTION guard_managed_media_object_history()"))
        bind.execute(sa.text(f"CREATE TRIGGER managed_media_no_truncate BEFORE TRUNCATE ON {TABLE} "
                             "FOR EACH STATEMENT EXECUTE FUNCTION guard_managed_media_object_history()"))
        bind.execute(sa.text(f"CREATE TRIGGER managed_media_validate BEFORE INSERT ON {TABLE} "
                             "FOR EACH ROW EXECUTE FUNCTION validate_managed_media_object_identity()"))


def downgrade():
    bind = op.get_bind()
    postgres = bind.dialect.name == "postgresql"
    if postgres:
        owner = bind.execute(sa.text("SELECT c.relowner=r.oid FROM pg_class c CROSS JOIN pg_roles r "
                                     "WHERE c.oid=to_regclass(:table) AND r.rolname=current_user"),
                             {"table": TABLE}).scalar()
        if not owner:
            raise RuntimeError("Owning migration role required to preserve native media")
        bind.execute(sa.text(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE"))
        bind.execute(sa.text(f"ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY"))
    try:
        if bind.execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first() is not None:
            raise RuntimeError("Native media object history must be preserved")
    finally:
        if postgres:
            bind.execute(sa.text(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY"))
    op.drop_table(TABLE)
    if postgres:
        bind.execute(sa.text("DROP FUNCTION validate_managed_media_object_identity()"))
        bind.execute(sa.text("DROP FUNCTION guard_managed_media_object_history()"))
