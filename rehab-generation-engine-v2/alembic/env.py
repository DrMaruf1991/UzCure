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
    # disable_existing_loggers=False: an in-process migration (tests, bootstrap) must never
    # silence every application logger that already exists (proven: default disables them).
    fileConfig(config.config_file_name, disable_existing_loggers=False)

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


_SCHEMA_TRACE_SQL = (
    "SELECT 't:'||tablename FROM pg_tables WHERE schemaname='public' "
    "UNION ALL SELECT 'i:'||indexname FROM pg_indexes WHERE schemaname='public' "
    "UNION ALL SELECT 'c:'||conrelid::regclass||'.'||conname FROM pg_constraint c "
    "JOIN pg_namespace n ON n.oid=c.connamespace WHERE n.nspname='public' "
    "UNION ALL SELECT 'a:'||table_name||'.'||column_name FROM information_schema.columns "
    "WHERE table_schema='public'"
)


def _schema_trace(ctx, step, heads, run_args) -> None:
    """Test instrument (ALEMBIC_SCHEMA_TRACE=1): print the schema after each step.

    tests/migrations/test_the_chain_round_trips_as_the_migration_role.py compares
    what each revision's upgrade adds and removes with what its downgrade removes
    and restores (E5: destructive and no-op downgrades).
    """
    rows = ctx.connection.exec_driver_sql(_SCHEMA_TRACE_SQL).scalars().all()
    print("SCHEMA_TRACE", step.up_revision_id, "|".join(sorted(rows)), flush=True)


def run_migrations_online() -> None:
    url = get_url()
    if not url:
        raise ValueError("DATABASE_URL environment variable not set")
    # PHI migrations (v961-v963, v1004, v1058, v1060) encrypt existing rows with
    # the live key: never under a generated one (E5-2).
    from app.core.encryption import require_durable_encryption_key

    require_durable_encryption_key()
    from contextlib import nullcontext
    from app.db.bootstrap_lock import bootstrap_lock
    supplied = config.attributes.get("connection")
    connectable = None if supplied is not None else create_engine(url, poolclass=pool.NullPool)
    connection_context = nullcontext(supplied) if supplied is not None else connectable.connect()
    with connection_context as connection, bootstrap_lock(connection):
        # Several revision ids exceed 32 chars (e.g. v963_encrypt_pending_registrations).
        # Alembic's default version table is VARCHAR(32), which truncates them on a
        # from-base build. Ensure the column is wide enough before migrations run —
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
            # E4-4: only the migrating role writes the version table, whatever
            # default privileges the runtime roles were given when it was made.
            from app.db.migration_privileges import revoke_runtime_writes_on_version_table

            revoke_runtime_writes_on_version_table(connection)
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            on_version_apply=(_schema_trace,) if os.environ.get("ALEMBIC_SCHEMA_TRACE") else (),
        )
        with context.begin_transaction():
            context.run_migrations()
            from app.db.source_permission_rls import restrict_source_permission_privileges

            restrict_source_permission_privileges(connection)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
