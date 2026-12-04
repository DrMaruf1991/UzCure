from logging.config import fileConfig
from sqlalchemy import create_engine, pool, text
from alembic import context
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Force UTF-8 stdout/stderr so migration print() statements containing non-ASCII
# characters (checkmarks, em-dashes, etc.) never crash on a non-UTF-8 console
# (e.g. Windows cp1251/cp1252). A migration must never fail because of a cosmetic
# print encoding issue. No-op where reconfigure is unavailable.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

from app.db.database import Base

# Register every ORM model on ``Base.metadata`` through the single canonical
# registry. Importing ``app.models`` executes ``app/models/__init__.py``, which
# imports every model module, so alembic's ``target_metadata`` sees the FULL table
# set (verified: identical 152 tables to the old explicit list).
#
# This file used to DUPLICATE that list (~113 explicit ``from app.models.X import
# Y`` lines). A duplicated list is a recurring-bug root: adding or removing a model
# meant updating two lists, and forgetting one silently broke migrations — exactly
# the v1032 regression, where deleting three model files left dangling imports here
# and the schema-drift gate went red. Deferring to the one registry removes that
# whole class of drift.
#
# ``tests/migrations/test_model_registry_complete.py`` guards the remaining drift
# vector: it asserts ``app.models`` imports every ``app/models/*.py`` file, so a new
# model can never be silently left unregistered here or anywhere else.
import app.models  # noqa: F401  (imported for its Base.metadata registration side effect)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_url() -> str:
    url = os.getenv("DATABASE_URL", "")
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    return url


def run_migrations_offline() -> None:
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = get_url()
    if not url:
        raise ValueError("DATABASE_URL environment variable not set")
    connectable = create_engine(url, poolclass=pool.NullPool)
    with connectable.connect() as connection:
        # в”Ђв”Ђ Cross-instance migration serialization (race fix) в”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђ
        # start.sh runs `alembic upgrade heads` on every container start. With
        # >1 instance (WEB_CONCURRENCY / multiple Azure instances) they would
        # otherwise all migrate at once вЂ” a real correctness hazard for any
        # non-idempotent or locking migration. A session-scoped Postgres
        # advisory lock makes exactly ONE instance migrate at a time; the others
        # block here, then find nothing to apply (alembic upgrade is idempotent).
        # The lock auto-releases if the holder's connection drops, so a crashed
        # migrator never deadlocks the rest (crash-safe). Postgres-only; other
        # backends (e.g. SQLite in tests, which don't use alembic anyway) skip it.
        # lock_timeout is a safety valve: if the lock can't be acquired in time
        # the boot fails loudly and the container restart retries, rather than
        # hanging forever.
        _MIGRATION_LOCK_ID = 778801  # distinct from scheduler lock (81810061)
        if connection.dialect.name == "postgresql":
            _lock_wait = os.environ.get("MIGRATION_LOCK_TIMEOUT", "300s")
            with connection.begin():
                connection.execute(text(f"SET lock_timeout = '{_lock_wait}'"))
                connection.execute(
                    text("SELECT pg_advisory_lock(:k)"), {"k": _MIGRATION_LOCK_ID}
                )

        # Several revision ids exceed 32 chars (e.g. v963_encrypt_pending_registrations).
        # Alembic's default version table is VARCHAR(32), which truncates them on a
        # from-base build. Ensure the column is wide enough before migrations run вЂ”
        # create it wide on a fresh DB, widen an existing narrow column otherwise.
        with connection.begin():
            connection.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS alembic_version ("
                    "version_num VARCHAR(255) NOT NULL, "
                    "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
                )
            )
            connection.execute(
                text("ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(255)")
            )
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
