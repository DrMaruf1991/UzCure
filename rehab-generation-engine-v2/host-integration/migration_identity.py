"""Reject an inconsistent migration identity before packaging any release."""
from __future__ import annotations

import ast
from pathlib import Path
import sys


def verify(root: Path) -> str:
    versions = root / 'alembic' / 'versions'
    revisions = {}
    for path in sorted(versions.glob('*.py')):
        if path.name == '__init__.py':
            continue
        values = {}
        for node in ast.parse(path.read_text(encoding='utf-8-sig'), filename=str(path)).body:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
            for target in targets:
                if isinstance(target, ast.Name) and target.id in ('revision', 'down_revision'):
                    values[target.id] = ast.literal_eval(node.value)
        revision = values.get('revision')
        if not isinstance(revision, str) or not revision or 'down_revision' not in values:
            raise ValueError(f'invalid migration identity: {path.name}')
        if revision in revisions:
            raise ValueError(f'duplicate migration identity: {revision}')
        parent = values['down_revision']
        parents = () if parent is None else (parent,) if isinstance(parent, str) else parent
        if not isinstance(parents, (tuple, list)) or not all(isinstance(value, str) and value for value in parents):
            raise ValueError(f'invalid migration parent: {revision}')
        revisions[revision] = tuple(parents)
    referenced = {parent for parents in revisions.values() for parent in parents}
    if referenced - revisions.keys():
        raise ValueError('missing migration parents: ' + ','.join(sorted(referenced - revisions.keys())))
    children = {revision: [] for revision in revisions}
    remaining = {revision: len(parents) for revision, parents in revisions.items()}
    for revision, parents in revisions.items():
        for parent in parents:
            children[parent].append(revision)
    ready = [revision for revision, count in remaining.items() if count == 0]
    visited = 0
    while ready:
        visited += 1
        for child in children[ready.pop()]:
            remaining[child] -= 1
            if remaining[child] == 0:
                ready.append(child)
    if visited != len(revisions):
        raise ValueError('migration cycle')
    heads = sorted(revisions.keys() - referenced)
    named = (root / 'alembic' / 'HEAD').read_text(encoding='utf-8').strip()
    if heads != [named]:
        raise ValueError(f'migration head mismatch: declared={named!r}, actual={heads!r}')
    return named


if __name__ == '__main__':
    try:
        print('migration_identity=VERIFIED head=' + verify(Path(sys.argv[1]).resolve()))
    except (ValueError, OSError, SyntaxError, IndexError) as error:
        print('REFUSED: ' + str(error), file=sys.stderr)
        raise SystemExit(2)
