"""Durable scoped source permission authority; no grants or clinical row changes."""

import importlib.util
from pathlib import Path
from alembic import op
import sqlalchemy as sa

revision = "v1197_source_permissions"
down_revision = "v1196_progress_snapshot_date"
branch_labels = None
depends_on = None
PREFIX = "source_permission_"
TABLES = tuple(
    PREFIX + s for s in ("resources", "grants", "revisions", "events", "usage", "dependencies")
)


def _frozen():
    path = Path(__file__).resolve().parents[1] / "frozen" / "source_permission_20261008.py"
    spec = importlib.util.spec_from_file_location("permission_rls_v1197", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _scope(name, *, private=False):
    return (
        sa.Column("scope_key", sa.String(40), nullable=False),
        sa.Column("clinic_id", sa.Integer(), sa.ForeignKey("clinics.id"), nullable=not private),
        sa.CheckConstraint(
            "(scope_key = 'public' AND clinic_id IS NULL) OR "
            "(clinic_id IS NOT NULL AND clinic_id > 0 AND scope_key = 'clinic:' || CAST(clinic_id AS VARCHAR))",
            name=f"ck_permission_{name}_scope",
        ),
    )


def upgrade():
    op.create_table(
        TABLES[0],
        sa.Column("id", sa.String(36), primary_key=True),
        *_scope("resource"),
        sa.Column("source_id", sa.String(200), nullable=False),
        sa.Column("dataset_id", sa.String(200), nullable=False),
        sa.Column("resource_id", sa.String(500)),
        sa.Column("resource_version", sa.String(200)),
        sa.Column("source_uri_sha256", sa.String(64)),
        sa.Column("content_sha256", sa.String(64)),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_permission_resource_source", TABLES[0], ["source_id", "dataset_id"])
    op.create_table(
        TABLES[1],
        sa.Column("id", sa.String(36), primary_key=True),
        *_scope("grant"),
        sa.Column("resource_id", sa.String(36), sa.ForeignKey(TABLES[0] + ".id"), nullable=False),
        sa.Column("current_revision", sa.Integer(), nullable=False),
        sa.CheckConstraint("current_revision >= 1", name="ck_permission_current_revision"),
        sa.UniqueConstraint("id", "scope_key", name="uq_permission_grant_scope"),
    )
    op.create_table(
        TABLES[2],
        sa.Column("grant_id", sa.String(36), primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        *_scope("revision"),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("authority_basis", sa.String(30)),
        sa.Column("evidence_reference", sa.Text()),
        sa.Column("evidence_sha256", sa.String(64)),
        sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("recorded_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["grant_id", "scope_key"], [TABLES[1] + ".id", TABLES[1] + ".scope_key"]
        ),
        sa.CheckConstraint("revision >= 1", name="ck_permission_revision_positive"),
    )
    if op.get_bind().dialect.name == "postgresql":
        op.create_foreign_key(
            "fk_permission_current_revision",
            TABLES[1],
            TABLES[2],
            ["id", "current_revision"],
            ["grant_id", "revision"],
            deferrable=True,
            initially="DEFERRED",
        )
    op.create_table(
        TABLES[3],
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("grant_id", sa.String(36), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        *_scope("event"),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_kind", sa.String(30), nullable=False),
        sa.Column("reason_reference", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["grant_id", "revision"], [TABLES[2] + ".grant_id", TABLES[2] + ".revision"]
        ),
        sa.ForeignKeyConstraint(
            ["grant_id", "scope_key"], [TABLES[1] + ".id", TABLES[1] + ".scope_key"]
        ),
        sa.UniqueConstraint("grant_id", "revision", name="uq_permission_revision_event"),
    )
    op.create_table(
        TABLES[4],
        sa.Column("id", sa.String(36), primary_key=True),
        *_scope("usage", private=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column(
            "job_id", sa.String(36), sa.ForeignKey("plan_generation_jobs.id"), nullable=False
        ),
        sa.Column("plan_revision", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id")),
        sa.Column("worker_id", sa.String(64)),
        sa.Column("worker_attempt", sa.Integer()),
        sa.Column("operation_key", sa.String(100), nullable=False),
        sa.Column("request_snapshot", sa.Text(), nullable=False),
        sa.Column("decision_fingerprint", sa.String(64), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("id", "scope_key", "job_id", name="uq_permission_usage_scope"),
        sa.UniqueConstraint("job_id", "operation_key", name="uq_permission_usage_operation"),
        sa.CheckConstraint("plan_revision >= 0", name="ck_permission_usage_revision"),
        sa.CheckConstraint(
            "(actor_id IS NOT NULL AND worker_id IS NULL AND worker_attempt IS NULL) OR "
            "(actor_id IS NULL AND worker_id IS NOT NULL AND worker_attempt > 0)",
            name="ck_permission_usage_actor",
        ),
    )
    op.create_table(
        TABLES[5],
        sa.Column("usage_id", sa.String(36), primary_key=True),
        sa.Column("grant_id", sa.String(36), primary_key=True),
        sa.Column("grant_revision", sa.Integer(), nullable=False),
        *_scope("dependency", private=True),
        sa.Column(
            "job_id", sa.String(36), sa.ForeignKey("plan_generation_jobs.id"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["usage_id", "scope_key", "job_id"],
            [TABLES[4] + ".id", TABLES[4] + ".scope_key", TABLES[4] + ".job_id"],
        ),
        sa.ForeignKeyConstraint(
            ["grant_id", "grant_revision"], [TABLES[2] + ".grant_id", TABLES[2] + ".revision"]
        ),
    )
    op.create_index("ix_permission_dependency_job", TABLES[5], ["job_id", "grant_id"])
    if op.get_bind().dialect.name == "postgresql":
        frozen = _frozen()
        frozen.apply_source_permission_policies(op.get_bind())
        frozen.restrict_source_permission_privileges(op.get_bind())


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # FORCE RLS hides history from an otherwise trusted non-bypass owner.
        # Verify ownership, serialize all writers, and count as the table owner.
        # Never interpret an RLS-filtered empty result as destructive authority.
        for table in TABLES:
            trusted = bind.execute(
                sa.text("""SELECT c.relowner=r.oid OR r.rolsuper
                FROM pg_class c CROSS JOIN pg_roles r
                WHERE c.oid=to_regclass(:table) AND r.rolname=current_user"""),
                {"table": table},
            ).scalar()
            if not trusted:
                raise RuntimeError(
                    "Only the owning migration role can prove permission history empty"
                )
        bind.execute(sa.text("LOCK TABLE " + ", ".join(TABLES) + " IN ACCESS EXCLUSIVE MODE"))
    for table in TABLES:
        forced = False
        if bind.dialect.name == "postgresql":
            forced = bind.execute(
                sa.text("SELECT relforcerowsecurity FROM pg_class WHERE oid=to_regclass(:table)"),
                {"table": table},
            ).scalar()
        try:
            if forced:
                bind.execute(sa.text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
            populated = bind.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first()
        finally:
            # The normal refusal is Python-side; restore before propagating it.
            # SQL failures roll back this DDL with the migration transaction.
            if forced:
                bind.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
        if populated:
            raise RuntimeError(
                "Source permission authority and usage history must be preserved before downgrade"
            )
    if bind.dialect.name == "postgresql":
        _frozen().drop_source_permission_policies(bind)
        op.drop_constraint("fk_permission_current_revision", TABLES[1], type_="foreignkey")
    for table in reversed(TABLES):
        op.drop_table(table)
    if bind.dialect.name == "postgresql":
        op.execute("DROP FUNCTION guard_source_permission_history()")
        op.execute("DROP FUNCTION guard_source_permission_head()")
