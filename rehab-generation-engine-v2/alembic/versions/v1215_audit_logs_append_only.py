"""v1215: the security audit trail (audit_logs) is append-only for every role but its owner.

F-08 (Fable red-team, b90074c): on staging audit_logs ids 1783-1786 and 1788-1791 are gone and the
hash chain is broken at 1787 and 1792. The runtime roles held DELETE and UPDATE on audit_logs (the
schema owner's default privileges grant SELECT, INSERT, UPDATE, DELETE on every table, and the
deploy bootstrap re-grants them on every run), so the API could erase or rewrite its own audit
evidence. audit_logs has no foreign key, so no cascade reaches it; the grants were the hole.

Upgrade, on PostgreSQL, for PUBLIC and every role other than the table owner that holds a privilege
on audit_logs: REVOKE DELETE, TRUNCATE, UPDATE; and to each of them that held UPDATE, GRANT UPDATE on
exactly (prev_hash, record_hash), the two columns the single-writer chainer
(app/services/audit_chain.py) stamps on a new row. INSERT and SELECT are unchanged. The host's
deploy/hetzner/bootstrap/db-roles.sh applies the same restriction after its broad grants, so a
re-run of the bootstrap cannot give the privileges back.

Downgrade gives each non-owner role that can INSERT into audit_logs the table-level UPDATE and DELETE
the default privileges grant (TRUNCATE was never granted by them) and drops the column grants.
No row is written or removed either way. SQLite has no privileges: both directions are no-ops there.

Revision ID: v1215_audit_logs_append_only
Revises: v1214_drop_ai_consent_table
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = "v1215_audit_logs_append_only"
down_revision = "v1214_drop_ai_consent_table"
branch_labels = None
depends_on = None

TABLE = "public.audit_logs"
CHAIN_COLUMNS = ("prev_hash", "record_hash")

_GRANTEES = text(
    """
    SELECT DISTINCT r.rolname, acl.privilege_type
      FROM pg_class c
      CROSS JOIN LATERAL aclexplode(c.relacl) acl
      JOIN pg_roles r ON r.oid = acl.grantee
     WHERE c.oid = to_regclass(:t) AND acl.grantee <> c.relowner
    """
)


def _grantees(bind) -> dict[str, set[str]]:
    held: dict[str, set[str]] = {}
    for role, privilege in bind.execute(_GRANTEES, {"t": TABLE}).all():
        held.setdefault(role, set()).add(privilege)
    return held


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    if bind.execute(text("SELECT to_regclass(:t)"), {"t": TABLE}).scalar() is None:
        raise RuntimeError("v1215 requires the existing audit_logs table")
    quote = bind.dialect.identifier_preparer.quote
    columns = ", ".join(CHAIN_COLUMNS)
    bind.execute(text(f"REVOKE DELETE, TRUNCATE, UPDATE ON {TABLE} FROM PUBLIC"))
    for role, privileges in sorted(_grantees(bind).items()):
        # REVOKE at table level also removes column-level UPDATE; the chainer's columns follow.
        bind.execute(text(f"REVOKE DELETE, TRUNCATE, UPDATE ON {TABLE} FROM {quote(role)}"))
        if "UPDATE" in privileges:
            bind.execute(text(f"GRANT UPDATE ({columns}) ON {TABLE} TO {quote(role)}"))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    quote = bind.dialect.identifier_preparer.quote
    for role, privileges in sorted(_grantees(bind).items()):
        if "INSERT" in privileges:
            bind.execute(text(f"GRANT UPDATE, DELETE ON {TABLE} TO {quote(role)}"))
