"""Frozen 2026-10-09: a downgrade proves it destroys no recorded fact before it drops one.

Loaded by path from the revisions that use it (as the other frozen modules are), so a
later edit to the application cannot change what an applied revision's downgrade does.

The rule the chain already kept in v1189, v1191-v1193, v1197, v1201 and v1204: when the
schema change a downgrade makes would remove a value the upgrade cannot give back, the
downgrade refuses and the whole run rolls back. The check counts as the table's owner
with FORCE ROW LEVEL SECURITY lifted under an ACCESS EXCLUSIVE lock, inside the
migration's own transaction (restored before it returns, or rolled back with the
refusal): a policy-filtered empty answer is never read as authority to destroy.
"""
from __future__ import annotations

import sqlalchemy as sa


def refuse_if_present(bind, table: str, predicate: str, reason: str) -> None:
    """Raise RuntimeError(reason) when any row of `table` satisfies `predicate`."""
    query = sa.text(f'SELECT 1 FROM "{table}" WHERE {predicate} LIMIT 1')
    if bind.dialect.name != "postgresql":
        if bind.execute(query).first() is not None:
            raise RuntimeError(reason)
        return
    trusted = bind.execute(
        sa.text(
            "SELECT c.relowner = r.oid OR r.rolsuper FROM pg_class c CROSS JOIN pg_roles r "
            "WHERE c.oid = to_regclass(:table) AND r.rolname = current_user"
        ),
        {"table": table},
    ).scalar()
    if trusted is None:
        return  # the table is not there: nothing it held can be destroyed
    if not trusted:
        raise RuntimeError(f"Only the owning migration role can prove {table} holds nothing to preserve")
    bind.execute(sa.text(f'LOCK TABLE "{table}" IN ACCESS EXCLUSIVE MODE'))
    forced = bind.execute(
        sa.text("SELECT relforcerowsecurity FROM pg_class WHERE oid = to_regclass(:table)"),
        {"table": table},
    ).scalar()
    if forced:
        bind.execute(sa.text(f'ALTER TABLE "{table}" NO FORCE ROW LEVEL SECURITY'))
    try:
        found = bind.execute(query).first() is not None
    finally:
        if forced:
            bind.execute(sa.text(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY'))
    if found:
        raise RuntimeError(reason)
