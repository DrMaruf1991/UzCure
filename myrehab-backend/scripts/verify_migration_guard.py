#!/usr/bin/env python3
"""Regression guard for the Alembic migration-guard parser.

Locks in two invariants so a past defect can never silently return:

1. ``parse_migration_file`` (in ``test_migrations.py``) must read
   ``down_revision`` correctly for every shape Alembic emits -- in particular
   the **multi-line tuple** used by merge migrations. A line-anchored regex
   once mis-read those tuples as empty, which manufactured phantom extra heads
   and hid missing parents. The unit cases below fail loudly if that regresses.

2. The real migration graph resolves to **exactly one head** with **no broken
   chains**, computed with that same (now-trusted) parser.

Pure standard library on purpose: the ``migration-guard`` CI job installs no
dependencies, so this must run without alembic. ASCII-only output so it cannot
crash on a non-UTF-8 Windows console.

Run from the backend/ directory:

    python scripts/verify_migration_guard.py
"""

import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from test_migrations import parse_migration_file  # noqa: E402  (after sys.path tweak)

VERSIONS_DIR = SCRIPT_DIR.parent / "alembic" / "versions"


def _parents(down):
    """Normalise a down_revision to a set of parent ids for comparison."""
    if down is None:
        return frozenset()
    if isinstance(down, (list, tuple)):
        return frozenset(down)
    return frozenset([down])


def _parse_source(source):
    """Write migration source to a temp file and parse it like the guard does.

    The file is closed before re-opening so this also works on Windows.
    """
    with tempfile.NamedTemporaryFile(
        "w", suffix=".py", delete=False, encoding="utf-8"
    ) as handle:
        handle.write(source)
        path = handle.name
    try:
        return parse_migration_file(path)
    finally:
        Path(path).unlink(missing_ok=True)


# (name, source, expected_revision, expected_parents)
PARSER_CASES = [
    (
        "multiline_tuple_plain",
        'revision = "child"\n'
        "down_revision = (\n"
        '    "parent_a",\n'
        '    "parent_b",\n'
        ")\n",
        "child",
        {"parent_a", "parent_b"},
    ),
    (
        # the exact shape that broke: annotated, multi-line, 3 parents
        "multiline_tuple_annotated",
        "from typing import Sequence, Union\n"
        'revision: str = "child"\n'
        "down_revision: Union[str, Sequence[str], None] = (\n"
        '    "parent_a",\n'
        '    "parent_b",\n'
        '    "parent_c",\n'
        ")\n",
        "child",
        {"parent_a", "parent_b", "parent_c"},
    ),
    (
        "singleline_tuple",
        'revision = "child"\ndown_revision = ("a", "b", "c")\n',
        "child",
        {"a", "b", "c"},
    ),
    (
        "single_string",
        'revision = "r1"\ndown_revision = "r0"\n',
        "r1",
        {"r0"},
    ),
    (
        "root_none",
        'revision = "root"\ndown_revision = None\n',
        "root",
        frozenset(),
    ),
]


def check_parser():
    """Verify the parser on every down_revision shape. Returns a list of errors."""
    errors = []
    for name, source, exp_rev, exp_parents in PARSER_CASES:
        rev, down = _parse_source(source)
        if rev != exp_rev:
            errors.append(f"[parser:{name}] revision {rev!r} != {exp_rev!r}")
        if _parents(down) != frozenset(exp_parents):
            errors.append(
                f"[parser:{name}] parents {down!r} != {sorted(exp_parents)!r}"
            )
        # merges must come back as a list -- downstream isinstance(list) depends on it
        if len(exp_parents) > 1 and not isinstance(down, list):
            errors.append(
                f"[parser:{name}] merge parents must be a list, got "
                f"{type(down).__name__}"
            )
    return errors


def check_graph():
    """Recompute heads + missing parents from the real versions dir.

    Uses the same logic as the migration guard's main(). Returns
    (errors, head_set).
    """
    errors = []
    if not VERSIONS_DIR.exists():
        return [f"[graph] versions dir not found: {VERSIONS_DIR}"], set()

    revisions = {}
    referenced = set()
    for filepath in sorted(VERSIONS_DIR.glob("*.py")):
        if filepath.name == "__init__.py":
            continue
        rev, down = parse_migration_file(filepath)
        if not rev:
            continue
        parents = [] if down is None else (down if isinstance(down, list) else [down])
        revisions[rev] = parents
        referenced.update(parents)

    roots = {rev for rev, parents in revisions.items() if not parents}
    heads = set(revisions) - referenced - roots
    missing = referenced - set(revisions) - {None}

    if missing:
        errors.append(f"[graph] broken chain -- missing parents: {sorted(missing)}")
    # Single-head invariant. If a branch was created on purpose, reunite it with a
    # merge migration (`alembic merge heads`) -- this repo already does that (see the
    # *_merge_*.py migrations). Relax this check only if multiple heads become policy.
    if len(heads) != 1:
        errors.append(
            f"[graph] expected exactly 1 head, found {len(heads)}: {sorted(heads)}"
        )
    return errors, heads


def main():
    errors = check_parser()
    graph_errors, heads = check_graph()
    errors.extend(graph_errors)

    if errors:
        print("FAIL: migration-guard regression checks failed")
        for err in errors:
            print(f"  - {err}")
        return 1

    head = next(iter(heads))
    print(
        f"PASS: migration-guard regression OK "
        f"({len(PARSER_CASES)} parser cases; single head = {head})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
