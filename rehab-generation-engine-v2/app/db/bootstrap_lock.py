"""One database-wide coordinator for startup mutation and standalone migrations."""
from contextlib import contextmanager
import os
from sqlalchemy import text

BOOTSTRAP_LOCK_ID = 778801  # Existing migration namespace, shared deliberately.

@contextmanager
def bootstrap_lock(connection):
    if connection.dialect.name != "postgresql":
        raise RuntimeError("Coordinated bootstrap requires PostgreSQL")
    if connection.in_transaction():
        raise RuntimeError("Bootstrap coordinator requires an idle connection")
    with connection.begin():
        previous = connection.execute(text("SELECT current_setting('lock_timeout')")).scalar_one()
        connection.execute(text("SELECT set_config('lock_timeout', :timeout, false)"),
                           {"timeout": os.getenv("MIGRATION_LOCK_TIMEOUT", "300s")})
        connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": BOOTSTRAP_LOCK_ID})
    # Session lock survives committed stage transactions without pinning xmin.
    # On the same connection Alembic can acquire it reentrantly and release its
    # own acquisition; another boot/migrator always waits on this database key.
    try:
        yield connection
    finally:
        if connection.in_transaction():
            connection.rollback()
        with connection.begin():
            released = connection.execute(text("SELECT pg_advisory_unlock(:key)"),
                                          {"key": BOOTSTRAP_LOCK_ID}).scalar_one()
            if not released:
                raise RuntimeError("Bootstrap coordination ownership was lost")
            connection.execute(text("SELECT set_config('lock_timeout', :timeout, false)"),
                               {"timeout": previous})
