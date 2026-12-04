"""`previewed_at` is the Doctor's inspection record; exactly one function writes it.

Confirmation requires it (media_service.confirm_preview). It used to be written
by the byte reader (media_routes.read_content) whenever a read covered the whole
object, so a media element's `Range: bytes=0-`, browser preload or any embedding
page satisfied the Doctor-inspection gate. The only writer is now the explicit
inspection action, media_service.record_inspection.

This ratchet parses every module under app/ and refuses any other construct that
can write the attribute: attribute assignment (plain, augmented, annotated),
setattr(..., "previewed_at", ...), a `previewed_at=` keyword (ORM constructors,
`.values()`), a `"previewed_at"` key in a dict passed to `.update()`/`.values()`,
and SQL text that sets the column.
"""

from __future__ import annotations

import ast
import pathlib
import re

APP = pathlib.Path(__file__).resolve().parents[2] / "app"
OWNER = ("app/features/plan_generation/infrastructure/media_service.py", "record_inspection")
FIELD = "previewed_at"
SQL_WRITE = re.compile(r"\bSET\b[^;]*\bpreviewed_at\s*=|\bINSERT\b[^;]*\bpreviewed_at\b", re.I | re.S)


def _writers(tree: ast.AST, path: str) -> list[tuple[str, int, str]]:
    found: list[tuple[str, int, str]] = []
    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node

    def function_of(node: ast.AST) -> str | None:
        while node in parents:
            node = parents[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return node.name
        return None

    def report(node: ast.AST, kind: str) -> None:
        if (path, function_of(node)) != OWNER:
            found.append((path, getattr(node, "lineno", 0), kind))

    for node in ast.walk(tree):
        targets: list[ast.AST] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            targets = [node.target]
        for target in targets:
            for part in ast.walk(target):
                if isinstance(part, ast.Attribute) and part.attr == FIELD:
                    report(node, "attribute assignment")
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name == "setattr" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and node.args[1].value == FIELD:
                report(node, "setattr")
            if any(keyword.arg == FIELD for keyword in node.keywords):
                report(node, "keyword argument")
            if name in ("update", "values"):
                for argument in node.args:
                    if isinstance(argument, ast.Dict) and any(
                        isinstance(key, ast.Constant) and key.value == FIELD for key in argument.keys
                    ):
                        report(node, f"{name}() mapping")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and SQL_WRITE.search(node.value):
            report(node, "SQL text")
    return found


def scan(root: pathlib.Path = APP) -> list[tuple[str, int, str]]:
    found: list[tuple[str, int, str]] = []
    base = root.parent
    for module in sorted(root.rglob("*.py")):
        path = module.relative_to(base).as_posix()
        found.extend(_writers(ast.parse(module.read_text(encoding="utf-8"), filename=path), path))
    return found


def test_only_record_inspection_writes_previewed_at():
    assert scan() == [], "previewed_at is the Doctor's inspection; only media_service.record_inspection may write it"


def test_the_owner_still_writes_it():
    """The ratchet would pass vacuously if the owner stopped existing."""
    module = APP.parent / OWNER[0]
    tree = ast.parse(module.read_text(encoding="utf-8"))
    owner = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == OWNER[1]]
    assert len(owner) == 1
    assert any(isinstance(part, ast.Attribute) and part.attr == FIELD and isinstance(part.ctx, ast.Store) for part in ast.walk(owner[0]))


def test_the_ratchet_detects_each_write_form():
    sample = '''
def read(asset, db):
    asset.previewed_at = now
    setattr(asset, "previewed_at", now)
    Model(previewed_at=now)
    db.query(Model).update({"previewed_at": now})
    db.execute("UPDATE plan_generation_media SET previewed_at = now()")
'''
    kinds = [kind for _, _, kind in _writers(ast.parse(sample), "app/features/example.py")]
    assert kinds == ["attribute assignment", "setattr", "keyword argument", "update() mapping", "SQL text"]
