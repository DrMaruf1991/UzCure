"""FROZEN for the migration chain (DD-9), copied from app/db/rls_context_guard.py on 2026-10-05.

Revisions load this file by path (alembic/versions/_frozen loader lines), never the live
application module, so a later change to app/db/rls_context_guard.py cannot change what an applied revision
did. Never edit: tests/migrations/test_no_new_migration_imports_live_app_code.py pins its
SHA-256. A revision that needs different SQL freezes a new file.
"""
"""Require tenant context for the configured API role without changing mobile.

The existing policies enforce row membership once context exists. A restrictive
policy is ANDed with those policies, closing their allow-when-unset branch.
Trusted API system sessions already set app.bypass_rls under strict mode.
"""

import os

from sqlalchemy import text
from sqlalchemy.engine import make_url

POLICY_NAME = "api_requires_tenant_context"


def api_context_guard_enabled() -> bool:
    """API-only enforcement; never changes the shared permissive policies."""
    return os.environ.get("API_DATABASE_CONTEXT_GUARD", "").lower() in {
        "1", "true", "on", "yes",
    }


def context_guard_sql(table: str, role: str, *, quote) -> list[str]:
    table_name, role_name = quote(table), quote(role)
    condition = (
        "current_setting('app.bypass_rls', true) = 'on' OR "
        "NULLIF(current_setting('app.clinic_id', true), '') IS NOT NULL"
    )
    return [
        f"DROP POLICY IF EXISTS {POLICY_NAME} ON {table_name}",
        f"CREATE POLICY {POLICY_NAME} ON {table_name} AS RESTRICTIVE "
        f"FOR ALL TO {role_name} USING ({condition}) WITH CHECK ({condition})",
    ]


def apply_api_context_guards(connection, *, drop: bool = False) -> list[str]:
    if connection.dialect.name != "postgresql":
        return []
    url = os.environ.get("APP_DATABASE_URL", "")
    if not url:
        # Legacy single-role development/test installations have no separate
        # API principal. Production's settings validator already refuses them.
        return []
    role = make_url(url).username
    if not role:
        raise ValueError("APP_DATABASE_URL must name the API database role")
    privileged = connection.execute(text(
        "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=:role"
    ), {"role": role}).scalar_one()
    if privileged:
        raise ValueError("API context guard requires a non-bypass database role")
    if not drop and not api_context_guard_enabled():
        raise ValueError("API context guard requires API_DATABASE_CONTEXT_GUARD=true")
    tables = connection.execute(text(
        "SELECT DISTINCT tablename FROM pg_policies "
        "WHERE schemaname='public' AND (policyname LIKE '%clinic_isolation%' "
        "OR policyname=:policy) ORDER BY tablename"
    ), {"policy": POLICY_NAME}).scalars().all()
    quote = connection.dialect.identifier_preparer.quote
    for table in tables:
        statements = context_guard_sql(table, role, quote=quote)
        for statement in statements[:1] if drop else statements:
            connection.execute(text(statement))
    return tables
