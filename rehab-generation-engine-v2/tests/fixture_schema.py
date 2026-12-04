"""The one way a test builds a partial schema: a closed foreign-key subgraph.

RC-019 (2026-10-08). Engine fb0d453 added the real foreign key
``exercise_library.video_managed_object_id -> managed_media_objects.id``. Every
test that built ``exercise_library`` on its own -- ``__table__.create(...)``,
``__table__.to_metadata(MetaData())`` or ``create_all(tables=[...])`` with a
hand-picked list -- then failed before its first assertion with
``NoReferencedTableError`` (SQLite and PostgreSQL) or ``UndefinedTable``
(PostgreSQL). The production model and migrations were correct; each fixture
held its own stale copy of "which tables does this table need".

Invariant: an isolated fixture schema is a closed subgraph of the real model
metadata -- every foreign-key target of every table it creates or copies is
created or copied with it. The closure is computed here from the models
themselves, so a later foreign key extends every fixture automatically instead
of breaking them one by one. The invariant must hold at CREATION: copies are
created with ``create_tables`` (or ``create_all`` on their own closed MetaData),
never with ``Table.create`` on one copy, which created exercise_library without
managed_media_objects on PostgreSQL (RC-019b). No API hands back one lone copy.
``tests/unit/test_fixture_schema_is_fk_closed.py`` rejects any test that copies,
creates or drops a model table outside this module.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import MetaData, Table
from sqlalchemy.schema import sort_tables


def _table(item: Any) -> Table:
    table = getattr(item, "__table__", item)
    if not isinstance(table, Table):
        raise TypeError(f"a mapped model or Table is required, not {item!r}")
    return table


def _flatten(items: Iterable[Any]) -> list[Table]:
    out: list[Table] = []
    for item in items:
        if isinstance(item, (list, tuple, set, frozenset)):
            out.extend(_flatten(item))
        else:
            out.append(_table(item))
    return out


def fk_closure(*items: Any) -> list[Table]:
    """``items`` plus every table they transitively reference, dependency-ordered.

    Targets are resolved through each table's own MetaData after every
    application model is registered. A target that cannot be resolved there is
    an open real model graph and raises, rather than being silently skipped.
    """
    import app.models  # noqa: F401 -- registers every application model

    from app.models.exercise_media_registration import ExerciseMediaRegistration
    from app.models.media_asset import ExerciseMediaAssociation
    from app.models.retrieval_embedding_call import RetrievalEmbeddingCall

    seen: list[Table] = []
    pending = _flatten(items)
    while pending:
        table = pending.pop()
        if any(table is known for known in seen):
            continue
        seen.append(table)
        for fk in table.foreign_keys:
            pending.append(fk.column.table)
        # A registry row's managed object is resolved per clinic from
        # exercise_library AND exercise_media_registrations (v1208): a schema
        # holding the registry row without its registrations cannot resolve one.
        registrations = ExerciseMediaRegistration.__table__
        if table.name == "exercise_library" and table.metadata is registrations.metadata:
            pending.append(registrations)
            # ... and its video identity lives in exercise_media_associations (v1221).
            pending.append(ExerciseMediaAssociation.__table__)
        # The paid-call ledger is two tables (R14): the wire budget
        # (wire_spend_budget) sums model calls AND query embeddings of a job, so a
        # schema holding plan_generation_calls without retrieval_embedding_calls
        # cannot price a request. No foreign key states that companionship.
        embeddings = RetrievalEmbeddingCall.__table__
        if table.name == "plan_generation_calls" and table.metadata is embeddings.metadata:
            pending.append(embeddings)
    return list(sort_tables(seen))


def copy_tables(metadata: MetaData, *items: Any) -> list[Table]:
    """Copy ``items`` and their foreign-key closure into ``metadata``.

    Returns the copies (closure included, dependency-ordered) so a caller can
    adapt dialect-specific column types on every table it will create. A table
    already present in ``metadata`` is reused, never redefined.
    """
    copies: list[Table] = []
    for table in fk_closure(*items):
        existing = metadata.tables.get(table.key)
        copies.append(existing if existing is not None else table.to_metadata(metadata))
    return copies


def _sqlite_renders(column_type: Any) -> bool:
    from sqlalchemy.dialects import sqlite
    from sqlalchemy.exc import CompileError

    try:
        sqlite.dialect().type_compiler_instance.process(column_type)
    except (CompileError, AttributeError):
        return False
    return True


def sqlite_portable(copies: Iterable[Table]) -> list[Table]:
    """Give fixture COPIES column types SQLite can render (DDL only).

    PostgreSQL-only types (ARRAY, JSONB, vectors, ...) become JSON when they hold
    JSON-shaped values and TEXT otherwise. Only copies may be adapted: the
    application's own model tables keep their real types, and no global compile
    hook is involved, so a schema never depends on which test module happened
    to be imported first (RC-019b). Returns the adapted tables.
    """
    from sqlalchemy import ARRAY, JSON, Text

    from app.db.database import Base

    adapted = list(copies)
    for table in adapted:
        if table.metadata is Base.metadata:
            raise ValueError(f"refusing to change the real model table {table.name}; copy it first")
        for column in table.columns:
            if not _sqlite_renders(column.type):
                column.type = JSON() if isinstance(column.type, (ARRAY, JSON)) else Text()
    return adapted


def create_tables(bind: Any, *items: Any) -> list[Table]:
    """Create ``items`` and every table they reference on ``bind``; existing tables are kept.

    PostgreSQL gets the real tables. On SQLite each table of the same closed
    subgraph is created as the real model table when SQLite can render every
    column (so model DDL listeners run, e.g. plan_generation_jobs creating its
    checkpoint entries), and otherwise as a portable copy (``sqlite_portable``)
    -- never through a global compile hook. Any DDL failure is raised: a
    requested table is never silently skipped.
    """
    tables = fk_closure(*items)
    if bind.dialect.name == "sqlite":
        for table in tables:
            _create_on_sqlite(bind, table)
        return tables
    for metadata in _metadatas(tables):
        metadata.create_all(bind=bind, tables=[t for t in tables if t.metadata is metadata], checkfirst=True)
    return tables


def _sqlite_renders_table(table: Table) -> bool:
    return all(_sqlite_renders(column.type) for column in table.columns)


def _create_on_sqlite(bind: Any, table: Table) -> None:
    if _sqlite_renders_table(table):
        table.create(bind=bind, checkfirst=True)
        return
    # A portable copy that still resolves its foreign keys: its closure is
    # copied alongside (for DDL rendering only); the caller creates the closure.
    portable = MetaData()
    sqlite_portable(copy_tables(portable, table))
    portable.tables[table.key].create(bind=bind, checkfirst=True)


def create_sqlite_model_schema(bind: Any, *, skip: Iterable[str] = ()) -> list[str]:
    """Every application model table on a SQLite ``bind`` (real where renderable, else a portable copy).

    The whole model graph, so trivially FK-closed. A table SQLite itself rejects
    (a PostgreSQL-only default or constraint expression) is reported in the
    return value, deterministically and independent of test order -- never
    hidden behind a compile hook another module may or may not have installed.
    """
    from sqlalchemy.exc import CompileError, OperationalError

    import app.models  # noqa: F401 -- registers every application model
    from app.db.database import Base

    if bind.dialect.name != "sqlite":
        raise ValueError("create_sqlite_model_schema is the SQLite path; use create_tables or migrations")
    skipped = set(skip)
    rejected: list[str] = []
    for table in Base.metadata.sorted_tables:
        if table.name in skipped:
            continue
        try:
            _create_on_sqlite(bind, table)
        except (CompileError, OperationalError):
            rejected.append(table.name)
    return rejected


def drop_set(*items: Any) -> list[Table]:
    """``items`` plus every table ``create_tables(items)`` added that depends on them.

    ``create_tables`` builds the closure, which can include dependents (v1208:
    exercise_library brings exercise_media_registrations). Dropping only the named
    table would then fail on the dependent's foreign key, so the drop set is the
    named tables plus each closure member that references one of them, directly
    or transitively. Tables the named items merely reference are never dropped.
    """
    drop = _flatten(items)
    closure = fk_closure(*items)
    changed = True
    while changed:
        changed = False
        for table in closure:
            if any(table is known for known in drop):
                continue
            if any(fk.column.table is target for fk in table.foreign_keys for target in drop):
                drop.append(table)
                changed = True
    return drop


def drop_tables(bind: Any, *items: Any) -> None:
    """Drop ``items`` and the dependents ``create_tables`` added for them (never their
    referenced tables), dependents first. Mirrors ``create_tables`` so a fixture that
    creates then re-creates the same items round-trips."""
    tables = list(sort_tables(drop_set(*items)))
    for metadata in _metadatas(tables):
        metadata.drop_all(bind=bind, tables=[t for t in tables if t.metadata is metadata], checkfirst=True)


def _metadatas(tables: list[Table]) -> list[MetaData]:
    out: list[MetaData] = []
    for table in tables:
        if not any(table.metadata is known for known in out):
            out.append(table.metadata)
    return out
