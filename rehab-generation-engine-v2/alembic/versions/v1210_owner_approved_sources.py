"""Owner-approved evidence sources: owner_decision authority and dataset rules.

Root (2026-10-09): engine e95251c made PubMed and openFDA require registry
authority and v1200 created the tables, but nothing provisioned the sources
the owner had approved, and the evaluator demanded a content-bound grant per
record, which no one can issue before a search returns. Staging held every
case on SOURCE_PERMISSION_REQUIRED with 0 rows in all six tables.

This revision:
1. lets the owner's versioned decision exist without a reviewing user
   (CHECK-enforced, owner rows only; the insert policies still require a real
   admin for every authenticated write, so no session can forge one);
2. records the decision frozen in alembic/frozen/owner_sources_20261009.py
   (generated from app/features/plan_generation/source_grants/owner_approved.py,
   which a guard test keeps equal to it) as rows bound to the manifest sha256.

Named v1210 to leave v1209 to the identity/sweep index branch, which must be
re-chained after this revision when it lands.
"""

from datetime import datetime
import importlib.util
from pathlib import Path

from alembic import op
import sqlalchemy as sa

revision = "v1210_owner_approved_sources"
down_revision = "v1208_exercise_media_registrations"
branch_labels = None
depends_on = None

OWNER_TABLES = (
    "source_permission_resources", "source_permission_grants",
    "source_permission_revisions", "source_permission_events",
)
RESOURCE_CHECK = (
    "(created_by IS NOT NULL AND owner_manifest_sha256 IS NULL) OR "
    "(created_by IS NULL AND owner_manifest_sha256 IS NOT NULL AND length(owner_manifest_sha256) = 64)"
)
REVISION_CHECK = (
    "(COALESCE(authority_basis, '') = 'owner_decision' AND reviewed_by IS NULL) OR "
    "(COALESCE(authority_basis, '') <> 'owner_decision' AND reviewed_by IS NOT NULL AND recorded_by IS NOT NULL)"
)
EVENT_CHECK = (
    "actor_id IS NOT NULL OR event_kind IN ('owner_decision_issued', 'owner_decision_revoked')"
)
NULLABLE = (
    ("source_permission_resources", "created_by"),
    ("source_permission_revisions", "reviewed_by"),
    ("source_permission_revisions", "recorded_by"),
    ("source_permission_events", "actor_id"),
)
CHECKS = (
    ("source_permission_resources", "ck_permission_resource_creator", RESOURCE_CHECK),
    ("source_permission_revisions", "ck_permission_revision_reviewer", REVISION_CHECK),
    ("source_permission_events", "ck_permission_event_actor", EVENT_CHECK),
)


def _frozen(name="owner_sources_20261009"):
    """The decision as frozen for this revision (DD-9): never the live module."""
    path = Path(__file__).resolve().parents[1] / "frozen" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _postgres():
    return op.get_bind().dialect.name == "postgresql"


def _require_table_owner(bind, tables):
    # Owner rows bypass the admin-actor insert policies only because the table
    # owner writes them with FORCE RLS lifted inside this transaction.
    for table in tables:
        owner = bind.execute(sa.text("""SELECT c.relowner=r.oid FROM pg_class c
            CROSS JOIN pg_roles r WHERE c.oid=to_regclass(:t) AND r.rolname=current_user"""),
            {"t": table}).scalar()
        if not owner:
            raise RuntimeError("The owning migration role is required to record the owner's decision")


class _OwnerWrite:
    """Lift FORCE RLS for the table owner only for this transaction's writes."""

    def __init__(self, bind, tables):
        self.bind, self.tables, self.forced = bind, tables, []

    def __enter__(self):
        if self.bind.dialect.name != "postgresql":
            return self
        _require_table_owner(self.bind, self.tables)
        self.bind.execute(sa.text("LOCK TABLE " + ", ".join(self.tables) + " IN ACCESS EXCLUSIVE MODE"))
        for t in self.tables:
            if self.bind.execute(sa.text(
                "SELECT relforcerowsecurity FROM pg_class WHERE oid=to_regclass(:t)"), {"t": t}).scalar():
                self.bind.execute(sa.text(f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY"))
                self.forced.append(t)
        return self

    def __exit__(self, *exc):
        if exc[0] is None and self.bind.dialect.name == "postgresql":
            # Owner-row inserts queue the deferred current-revision FK check
            # (fk_permission_current_revision); PostgreSQL refuses ALTER TABLE
            # while trigger events are pending. Check them now: the FK is
            # still enforced, only earlier (gate claude-release1-full-816c5b5).
            self.bind.execute(sa.text("SET CONSTRAINTS ALL IMMEDIATE"))
        for t in self.forced:
            self.bind.execute(sa.text(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY"))
        return False


def _schema_upgrade():
    if _postgres():
        for table, column in NULLABLE:
            op.alter_column(table, column, existing_type=sa.Integer(), nullable=True)
        op.add_column("source_permission_resources", sa.Column("owner_manifest_sha256", sa.String(64), nullable=True))
        for table, name, condition in CHECKS:
            op.create_check_constraint(name, table, condition)
        return
    for table in sorted({t for t, _ in NULLABLE} | {t for t, _, _ in CHECKS}):
        with op.batch_alter_table(table) as batch:
            for t, column in NULLABLE:
                if t == table:
                    batch.alter_column(column, existing_type=sa.Integer(), nullable=True)
            if table == "source_permission_resources":
                batch.add_column(sa.Column("owner_manifest_sha256", sa.String(64), nullable=True))
            for t, name, condition in CHECKS:
                if t == table:
                    batch.create_check_constraint(name, condition)


def _tables():
    resources = sa.table(
        "source_permission_resources", sa.column("id"), sa.column("scope_key"), sa.column("clinic_id"),
        sa.column("source_id"), sa.column("dataset_id"), sa.column("resource_id"),
        sa.column("resource_version"), sa.column("source_uri_sha256"), sa.column("content_sha256"),
        sa.column("created_by"), sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("owner_manifest_sha256"),
    )
    grants = sa.table(
        "source_permission_grants", sa.column("id"), sa.column("resource_id"), sa.column("scope_key"),
        sa.column("clinic_id"), sa.column("current_revision"),
    )
    revisions = sa.table(
        "source_permission_revisions", sa.column("grant_id"), sa.column("revision"),
        sa.column("scope_key"), sa.column("clinic_id"), sa.column("snapshot", sa.JSON()),
        sa.column("authority_basis"), sa.column("evidence_reference", sa.Text()),
        sa.column("evidence_sha256"), sa.column("reviewed_by"), sa.column("recorded_by"),
        sa.column("reviewed_at", sa.DateTime(timezone=True)),
    )
    events = sa.table(
        "source_permission_events", sa.column("id"), sa.column("grant_id"), sa.column("revision"),
        sa.column("scope_key"), sa.column("clinic_id"), sa.column("actor_id"),
        sa.column("recorded_at", sa.DateTime(timezone=True)), sa.column("event_kind"),
        sa.column("reason_reference", sa.Text()),
    )
    return resources, grants, revisions, events


def _record_owner_decision(bind):
    frozen = _frozen()
    decided_at = datetime.fromisoformat(frozen.DECIDED_AT)
    resources, grants, revisions, events = _tables()
    if bind.execute(sa.select(resources.c.id).where(resources.c.owner_manifest_sha256 == frozen.DIGEST)).first():
        return  # this exact decision is already recorded
    # Freeze encryption behavior with the migration; runtime decorators may change.
    encryptor = _frozen("encryption_20261005").get_encryptor()
    seen = set()
    for row in frozen.ROWS:
        if row["resource_id"] not in seen:
            seen.add(row["resource_id"])
            bind.execute(resources.insert().values(
                id=row["resource_id"], scope_key="public", clinic_id=None,
                created_by=None, created_at=decided_at, owner_manifest_sha256=frozen.DIGEST,
                **row["resource"],
            ))
        bind.execute(grants.insert().values(
            id=row["grant_id"], resource_id=row["resource_id"], scope_key="public", clinic_id=None,
            current_revision=row["revision"],
        ))
        bind.execute(revisions.insert().values(
            grant_id=row["grant_id"], revision=row["revision"], scope_key="public", clinic_id=None,
            snapshot=row["snapshot"], authority_basis=row["authority_basis"],
            evidence_reference=encryptor.encrypt(row["evidence_reference"]), evidence_sha256=row["evidence_sha256"],
            reviewed_by=None, recorded_by=None, reviewed_at=datetime.fromisoformat(row["reviewed_at"]),
        ))
        bind.execute(events.insert().values(
            id=row["grant_id"], grant_id=row["grant_id"], revision=row["revision"], scope_key="public",
            clinic_id=None, actor_id=None, recorded_at=decided_at, event_kind="owner_decision_issued",
            reason_reference=encryptor.encrypt("owner decision 2026-10-09: " + frozen.DIGEST),
        ))


def upgrade():
    _schema_upgrade()
    bind = op.get_bind()
    with _OwnerWrite(bind, OWNER_TABLES):
        _record_owner_decision(bind)


def downgrade():
    """Remove the owner's rows only while no use depends on them.

    Permission history is immutable to the runtime. Once a job has used an
    owner grant, the decision is part of that job's audit and this downgrade
    refuses (the v1200 pattern); revoke it with a new revision instead.
    """
    bind = op.get_bind()
    rows = _frozen().ROWS
    grant_ids = [r["grant_id"] for r in rows]
    resource_ids = sorted({r["resource_id"] for r in rows})
    ids = sa.bindparam("ids", expanding=True)
    rids = sa.bindparam("rids", expanding=True)
    with _OwnerWrite(bind, OWNER_TABLES + ("source_permission_dependencies",)):
        if bind.execute(sa.text(
            "SELECT 1 FROM source_permission_dependencies WHERE grant_id IN :ids LIMIT 1"
        ).bindparams(ids), {"ids": grant_ids}).first():
            raise RuntimeError(
                "Owner-approved sources have been used; revoke them with a new revision instead of downgrading"
            )
        if bind.execute(sa.text(
            "SELECT 1 FROM source_permission_revisions WHERE authority_basis='owner_decision' "
            "AND grant_id NOT IN :ids LIMIT 1").bindparams(ids), {"ids": grant_ids}).first():
            raise RuntimeError("Unknown owner_decision rows exist; refusing to drop their authority basis")
        guarded = ("source_permission_revisions", "source_permission_events", "source_permission_resources")
        if _postgres():
            for t in guarded:
                bind.execute(sa.text(f"ALTER TABLE {t} DISABLE TRIGGER permission_history_immutable"))
            bind.execute(sa.text("SET CONSTRAINTS ALL DEFERRED"))
        try:
            bind.execute(sa.text("DELETE FROM source_permission_events WHERE grant_id IN :ids").bindparams(ids),
                         {"ids": grant_ids})
            # Revisions reference their grant immediately; the grant's pointer
            # to its current revision is deferred, so revisions go first.
            bind.execute(sa.text("DELETE FROM source_permission_revisions WHERE grant_id IN :ids").bindparams(ids),
                         {"ids": grant_ids})
            bind.execute(sa.text("DELETE FROM source_permission_grants WHERE id IN :ids").bindparams(ids),
                         {"ids": grant_ids})
            bind.execute(sa.text("DELETE FROM source_permission_resources WHERE id IN :rids").bindparams(rids),
                         {"rids": resource_ids})
        finally:
            if _postgres():
                bind.execute(sa.text("SET CONSTRAINTS ALL IMMEDIATE"))
                for t in guarded:
                    bind.execute(sa.text(f"ALTER TABLE {t} ENABLE TRIGGER permission_history_immutable"))
    if _postgres():
        for table, name, _ in CHECKS:
            op.drop_constraint(name, table, type_="check")
        op.drop_column("source_permission_resources", "owner_manifest_sha256")
        for table, column in NULLABLE:
            op.alter_column(table, column, existing_type=sa.Integer(), nullable=False)
        return
    for table in sorted({t for t, _ in NULLABLE} | {t for t, _, _ in CHECKS}):
        with op.batch_alter_table(table) as batch:
            for t, name, _ in CHECKS:
                if t == table:
                    batch.drop_constraint(name, type_="check")
            if table == "source_permission_resources":
                batch.drop_column("owner_manifest_sha256")
            for t, column in NULLABLE:
                if t == table:
                    batch.alter_column(column, existing_type=sa.Integer(), nullable=False)
