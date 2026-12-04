"""Only the migrating role may write the migration version table (E4-4).

`alembic/env.py` creates `alembic_version` at the first boot of a fresh
database. The deploy bootstrap's `ALTER DEFAULT PRIVILEGES ... GRANT SELECT,
INSERT, UPDATE, DELETE ON TABLES` then applies to it, and the bootstrap's
REVOKE runs only when the table already exists, i.e. never on a fresh
database: staging granted `arwd` on `alembic_version` to both runtime roles.
A runtime role that can rewrite the schema version can make the next deploy
skip or replay migrations.

This runs on every migration, after the table exists, so whatever default
privileges a role carries, only the migrating role keeps write access.
Reading the version stays allowed (health checks report it).
"""

from __future__ import annotations

from sqlalchemy import text

VERSION_TABLE = "alembic_version"

REVOKE_RUNTIME_WRITES = f"""
DO $$
DECLARE grantee_name text;
BEGIN
    FOR grantee_name IN
        SELECT DISTINCT g.grantee
        FROM information_schema.role_table_grants g
        WHERE g.table_schema = current_schema()
          AND g.table_name = '{VERSION_TABLE}'
          AND g.privilege_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE')
          AND g.grantee <> current_user
    LOOP
        IF grantee_name = 'PUBLIC' THEN
            EXECUTE 'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON {VERSION_TABLE} FROM PUBLIC';
        ELSE
            EXECUTE format(
                'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON {VERSION_TABLE} FROM %I', grantee_name
            );
        END IF;
    END LOOP;
END $$;
"""


def revoke_runtime_writes_on_version_table(connection) -> bool:  # noqa: ANN001
    """Withdraw every write grant on the version table from all but the
    migrating role. PostgreSQL only; returns whether it ran."""
    if connection.dialect.name != "postgresql":
        return False
    connection.execute(text(REVOKE_RUNTIME_WRITES))
    return True
