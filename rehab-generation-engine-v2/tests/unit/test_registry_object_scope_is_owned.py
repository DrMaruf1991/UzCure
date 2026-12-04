"""Recurrence guard: one owner decides which managed object a clinic resolves for a registry row.

The global ``exercise_library.video_managed_object_id`` names only a public object.
It is written in exactly one place (catalogue_media.register_catalogue_object),
under ``if obj.clinic_id is None``; it is read in exactly one place
(source_permission_repo.registered_object_id). Any other reader would bypass the
per-clinic resolution and reintroduce "one clinic's licence decides another
clinic's availability"; any other writer could put a clinic-scoped object on the
global row again. The v1208 frozen policy SQL is the runtime policy SQL.
"""
import ast
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app"
COLUMN = "video_managed_object_id"
WRITER = ("app/features/plan_generation/infrastructure/catalogue_media.py", "register_catalogue_object")
READER = ("app/features/plan_generation/infrastructure/source_permission_repo.py", "registered_object_id")


def _uses():
    for path in APP.rglob("*.py"):
        rel = path.relative_to(ROOT).as_posix()
        if rel == "app/models/exercise_library.py":
            continue  # the column declaration
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == COLUMN:
                owner, guard = node, None
                while owner in parents and not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if isinstance(parents[owner], ast.If) and owner in parents[owner].body and guard is None:
                        guard = ast.unparse(parents[owner].test)
                    owner = parents[owner]
                name = owner.name if isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)) else "<module>"
                yield rel, name, isinstance(node.ctx, ast.Store), guard


def test_the_global_column_has_one_writer_and_it_writes_only_a_public_object():
    writes = [(rel, name, guard) for rel, name, store, guard in _uses() if store]
    assert writes == [(*WRITER, "obj.clinic_id is None")], writes


def test_every_reader_resolves_through_the_one_scope_rule():
    reads = {(rel, name) for rel, name, store, _ in _uses() if not store}
    assert reads <= {WRITER, READER}, sorted(reads - {WRITER, READER})


def test_the_frozen_registration_policy_is_the_runtime_policy():
    from app.db.native_media_rls import registration_policy_sql

    path = ROOT / "alembic" / "frozen" / "media_registration_20261008.py"
    spec = importlib.util.spec_from_file_location("media_registration_frozen_check", path)
    frozen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(frozen)
    assert frozen.registration_policy_sql() == registration_policy_sql()
