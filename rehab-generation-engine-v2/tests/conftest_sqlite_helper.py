"""Helper: create all SQLAlchemy tables in SQLite, skipping PG-specific column types."""

from sqlalchemy import ARRAY as SA_ARRAY, event
from sqlalchemy.dialects.postgresql import ARRAY as PG_ARRAY, JSONB, UUID

_PG_ONLY_TYPES = (SA_ARRAY, PG_ARRAY, JSONB, UUID)


def _table_has_pg_only_type(table, dialect) -> bool:
    """Detect only types that remain PostgreSQL-only for this dialect.

    ``with_variant(..., "sqlite")`` columns expose their PostgreSQL base type
    through ``col.type`` even though SQLAlchemy has a valid SQLite variant.
    Inspecting the selected dialect implementation prevents the safe helper
    from silently omitting otherwise portable tables such as notifications.
    """
    for col in table.columns:
        if not isinstance(col.type, _PG_ONLY_TYPES):
            continue
        variants = getattr(col.type, "_variant_mapping", {})
        if dialect.name not in variants:
            return True
    return False


def create_all_sqlite_safe(engine, base):
    """Create all tables that don't use PostgreSQL-specific types."""
    for table in base.metadata.sorted_tables:
        if not _table_has_pg_only_type(table, engine.dialect):
            table.create(bind=engine, checkfirst=True)


def drop_all_sqlite_safe(engine, base):
    """Drop all tables that were created (no PG-specific columns)."""
    for table in reversed(base.metadata.sorted_tables):
        if not _table_has_pg_only_type(table, engine.dialect):
            table.drop(bind=engine, checkfirst=True)


def relax_check_constraints(engine):
    """Disable SQLite CHECK enforcement for this engine.

    ONLY for tests that must seed LEGACY, pre-constraint data — e.g. a stale
    'active' DoctorPatient assignment with a set episode_ended_at — to verify how
    the system reconciles or handles it. The table DDL still carries the
    constraint (create_all is unaffected); this only stops SQLite from enforcing
    it on the deliberately-invalid seed rows. Register BEFORE the first
    connection (i.e. before create_all). SQLite-only (the pragma has no
    equivalent elsewhere); a no-op on other dialects."""

    if engine.dialect.name != "sqlite":
        return engine

    @event.listens_for(engine, "connect")
    def _ignore_checks(dbapi_conn, _rec):  # pragma: no cover - trivial DBAPI glue
        dbapi_conn.execute("PRAGMA ignore_check_constraints = 1")

    return engine
