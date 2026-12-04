"""RC-019 guard: a test's partial schema is a closed foreign-key subgraph.

Three checks:

* the shared builder (tests/fixture_schema.py) returns the transitive
  foreign-key closure, dependency-ordered, and its copies compile to DDL;
* the hazard itself, measured: copying ``exercise_library`` alone into a fresh
  MetaData cannot even render CREATE TABLE (the gate's NoReferencedTableError);
* a ratchet over every test module: copying, creating or dropping a model table
  anywhere but the shared builder is refused, so a hand-picked table list can
  never again go stale silently when a model gains a foreign key.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from sqlalchemy import MetaData
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import NoReferencedTableError
from sqlalchemy.schema import CreateTable

from tests.fixture_schema import copy_tables, create_tables, drop_tables, fk_closure

TESTS = Path(__file__).resolve().parents[1]
BUILDER = TESTS / "fixture_schema.py"
# This module holds the one deliberate hazard probe (a lone copy) and is exempt.
EXEMPT = {BUILDER, Path(__file__).resolve()}


def test_closure_is_transitive_and_dependency_ordered():
    from app.models.exercise_library import ExerciseLibrary

    tables = fk_closure(ExerciseLibrary)
    names = [t.name for t in tables]
    # exercise_library -> managed_media_objects -> source_permission_resources,
    # clinics and users, and onward to everything those reference.
    assert {"exercise_library", "managed_media_objects", "source_permission_resources",
            "clinics", "users"} <= set(names)
    for table in tables:
        for fk in table.foreign_keys:
            target = fk.column.table
            assert target in tables, f"{table.name} -> {target.name} missing from the closure"
            if target is not table and not fk.use_alter and not fk.constraint.use_alter:
                cyclic = any(back.column.table is table for back in target.foreign_keys)
                if not cyclic:
                    assert names.index(target.name) < names.index(table.name)


def test_closure_of_a_closed_table_is_the_table_and_its_references_only():
    from app.models.clinic import Clinic

    closure = fk_closure(Clinic)
    expected = {Clinic.__table__}
    pending = [Clinic.__table__]
    while pending:
        for fk in pending.pop().foreign_keys:
            if fk.column.table not in expected:
                expected.add(fk.column.table)
                pending.append(fk.column.table)
    assert set(closure) == expected


def test_a_lone_copy_of_exercise_library_cannot_render_ddl():
    """The measured root: an isolated copy without its FK target."""
    from app.models.exercise_library import ExerciseLibrary

    lone = ExerciseLibrary.__table__.to_metadata(MetaData())  # deliberate hazard probe
    with pytest.raises(NoReferencedTableError, match="managed_media_objects"):
        CreateTable(lone).compile(dialect=postgresql.dialect())


def test_builder_copies_render_ddl():
    from app.models.plan_generation_media import PlanGenerationMedia

    metadata = MetaData()
    copies = copy_tables(metadata, PlanGenerationMedia)
    assert "managed_media_objects" in metadata.tables
    for table in copies:
        CreateTable(table).compile(dialect=postgresql.dialect())
    # Copying again reuses, never redefines.
    assert copy_tables(metadata, PlanGenerationMedia) == copies


def test_sqlite_portable_adapts_copies_only():
    from sqlalchemy import ARRAY, JSON

    from app.models.exercise_library import ExerciseLibrary
    from tests.fixture_schema import sqlite_portable

    with pytest.raises(ValueError, match="real model table"):
        sqlite_portable([ExerciseLibrary.__table__])
    assert isinstance(ExerciseLibrary.__table__.c.equipment_materials.type, ARRAY)
    metadata = MetaData()
    sqlite_portable(copy_tables(metadata, ExerciseLibrary))
    assert isinstance(metadata.tables["exercise_library"].c.equipment_materials.type, JSON)
    assert isinstance(ExerciseLibrary.__table__.c.equipment_materials.type, ARRAY)


def test_builder_creates_the_closure_on_postgresql_in_a_fresh_schema():
    """RC-019b: SQLite never validates REFERENCES at DDL time; PostgreSQL does."""
    import os
    import uuid

    from sqlalchemy import create_engine, inspect, text

    from app.models.exercise_library import ExerciseLibrary
    from tests.conftest import assert_safe_destructive_target

    url = os.environ.get("TEST_DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("disposable PostgreSQL URL required")
    admin = create_engine(url)
    assert_safe_destructive_target(admin)
    schema = "fixture_closure_" + uuid.uuid4().hex
    with admin.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        create_tables(engine, copy_tables(MetaData(), ExerciseLibrary))
        present = set(inspect(engine).get_table_names(schema=schema))
        assert {"exercise_library", "managed_media_objects", "source_permission_resources"} <= present
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_builder_creates_closure_and_drops_only_the_named_table(tmp_path):
    from sqlalchemy import create_engine, inspect

    from app.models.managed_media_object import ManagedMediaObject

    engine = create_engine(f"sqlite:///{tmp_path / 'closure.db'}")
    created = create_tables(engine, ManagedMediaObject)
    present = set(inspect(engine).get_table_names())
    assert {t.name for t in created} <= present
    assert {"managed_media_objects", "source_permission_resources", "clinics", "users"} <= present
    drop_tables(engine, ManagedMediaObject)
    after = set(inspect(engine).get_table_names())
    assert "managed_media_objects" not in after
    assert after == present - {"managed_media_objects"}
    engine.dispose()


# ── the ratchet ──────────────────────────────────────────────────────────


def _full_schema_loop(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    """`for t in <metadata>.sorted_tables:` creates the whole model graph: closed."""
    current = parents.get(node)
    while current is not None:
        if isinstance(current, ast.For):
            iterable = current.iter
            if (isinstance(iterable, ast.Call) and isinstance(iterable.func, ast.Name)
                    and iterable.func.id == "reversed" and len(iterable.args) == 1):
                iterable = iterable.args[0]
            source = ast.unparse(iterable)
            if source.endswith(".sorted_tables") or source.endswith(".tables.values()"):
                return True
        current = parents.get(current)
    return False


def partial_schema_builders(path: Path) -> list[str]:
    """Every call in ``path`` that copies/creates/drops a chosen subset of tables."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        attr = node.func.attr
        receiver = node.func.value
        keywords = {k.arg for k in node.keywords}
        hit = False
        if attr == "to_metadata":
            hit = True
        elif attr in {"create_all", "drop_all"} and "tables" in keywords:
            hit = True
        elif attr in {"create", "drop"}:
            if isinstance(receiver, ast.Attribute) and receiver.attr == "__table__":
                hit = True
            elif (
                node.args  # Table.create(engine): the positional bind (RC-019b)
                or keywords & {"bind", "checkfirst"}
                or (isinstance(receiver, ast.Name) and _loop_variable(receiver.id, node, parents))
            ):
                # Any table object created/dropped on its own, whatever its
                # receiver; only a loop over the whole model graph is closed.
                hit = not _full_schema_loop(node, parents)
        if hit:
            found.append(f"{path.relative_to(TESTS.parent).as_posix()}:{node.lineno}: {ast.unparse(node.func)}")
    return found


def _loop_variable(name: str, node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    current = parents.get(node)
    while current is not None:
        if isinstance(current, (ast.For, ast.comprehension)) and isinstance(current.target, ast.Name):
            if current.target.id == name:
                return True
        current = parents.get(current)
    return False


def test_no_test_builds_a_partial_schema_outside_the_shared_builder():
    offenders = [
        hit
        for path in sorted(TESTS.rglob("*.py"))
        if path.resolve() not in EXEMPT and "__pycache__" not in path.parts
        for hit in partial_schema_builders(path)
    ]
    assert not offenders, (
        f"{len(offenders)} partial-schema builds bypass tests/fixture_schema.py "
        "(copy_tables/create_tables/drop_tables keep every FK target):\n" + "\n".join(offenders)
    )


def test_sqlite_creation_needs_no_other_test_module_in_a_fresh_interpreter():
    """RC-019b recurrence guard: no import-order or global-compile-hook dependency.

    A fresh interpreter imports only the builder and the models -- no other test
    module -- and must still create the FK-closed schema on SQLite, both for an
    explicit closure and for the whole model graph.
    """
    import os
    import subprocess
    import sys

    code = "\n".join([
        "import sqlalchemy as sa",
        "from tests.fixture_schema import create_tables, create_sqlite_model_schema",
        "from app.models.exercise_library import ExerciseLibrary",
        "from app.models.plan_generation_media import PlanGenerationMedia",
        "engine = sa.create_engine('sqlite://')",
        "create_tables(engine, PlanGenerationMedia, ExerciseLibrary)",
        "names = set(sa.inspect(engine).get_table_names())",
        "need = {'plan_generation_media', 'exercise_library', 'managed_media_objects'}",
        "assert need <= names, sorted(need - names)",
        # Model DDL listeners still run: the job table creates its checkpoint entries.
        "from app.models.plan_generation_job import PlanGenerationJob",
        "jobs = sa.create_engine('sqlite://')",
        "create_tables(jobs, PlanGenerationJob)",
        "assert 'plan_generation_checkpoint_entries' in set(sa.inspect(jobs).get_table_names())",
        "whole = sa.create_engine('sqlite://')",
        "rejected = create_sqlite_model_schema(whole)",
        "assert 'exercise_library' not in rejected and 'managed_media_objects' not in rejected, rejected",
        "assert 'exercise_library' in set(sa.inspect(whole).get_table_names())",
        "print('rejected', sorted(rejected))",
    ])
    done = subprocess.run([sys.executable, "-c", code], cwd=TESTS.parent, env=dict(os.environ),
                          capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stdout + done.stderr


def global_compile_hooks(path: Path) -> list[str]:
    """``@compiles(...)`` in a test module: a process-wide DDL change that silently
    alters every later schema build (RC-019b: exercise_library rendered only when
    test_worker_session_releases_its_connection had been imported first)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
            if name == "compiles":
                found.append(f"{path.relative_to(TESTS.parent).as_posix()}:{node.lineno}: compiles")
    return found


def test_no_test_installs_a_global_compile_hook():
    offenders = [
        hit
        for path in sorted(TESTS.rglob("*.py"))
        if path.resolve() not in EXEMPT and "__pycache__" not in path.parts
        for hit in global_compile_hooks(path)
    ]
    assert not offenders, (
        f"{len(offenders)} global compile hooks; tests/fixture_schema renders portable copies instead:\n"
        + "\n".join(offenders)
    )


def test_drop_removes_exactly_what_create_added_for_the_named_tables():
    """A fixture that creates then re-creates the same items round-trips on PostgreSQL.

    create_tables(ExerciseLibrary) also builds its dependent exercise_media_registrations
    (v1208); a drop of the named table alone then fails on the dependent's foreign key
    (full gate claude-fix-full-44fc70f-d115eb7: DependentObjectsStillExist). The drop set is
    the named tables plus the dependents create added, never the tables they reference.
    """
    from app.models.exercise_library import ExerciseLibrary
    from app.models.exercise_media_registration import ExerciseMediaRegistration
    from tests.fixture_schema import drop_set, fk_closure

    created = {t.name for t in fk_closure(ExerciseLibrary)}
    dropped = {t.name for t in drop_set(ExerciseLibrary)}
    assert ExerciseMediaRegistration.__table__.name in created
    # V4 (v1221): the exercise's video identity, exercise_media_associations, depends on it too.
    assert dropped == {"exercise_library", ExerciseMediaRegistration.__table__.name, "exercise_media_associations"}
    referenced_only = created - dropped
    for table in fk_closure(ExerciseLibrary):
        if table.name in referenced_only:
            assert not any(fk.column.table.name in dropped for fk in table.foreign_keys), table.name
