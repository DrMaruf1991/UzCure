#!/usr/bin/env python3
"""List absolute `app.*` imports under <root>/app and <root>/alembic that name no module in <root>.

A lazy import of a missing module only fails when its code path runs, so the deploy checks
the tree up front. Only the module is checked, never the names imported from it.
"""
import ast
import sys
from pathlib import Path


def unresolved_imports(root: Path) -> list[tuple[str, str]]:
    root = Path(root)
    found = set()
    for top in ("app", "alembic"):
        for path in sorted((root / top).rglob("*.py")):
            rel = path.relative_to(root).as_posix()
            try:
                tree = ast.parse(path.read_bytes(), rel)  # bytes: honours a BOM and a coding cookie
            except (SyntaxError, ValueError) as exc:  # ValueError: null bytes
                found.add(("<unparseable>", f"{rel}:{getattr(exc, 'lineno', None) or 0}"))
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    modules = [node.module]
                else:
                    continue
                for module in modules:
                    if module != "app" and not module.startswith("app."):
                        continue
                    base = root.joinpath(*module.split("."))
                    if not (base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()):
                        found.add((module, f"{rel}:{node.lineno}"))
    return sorted(found)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: check-imports-resolve.py <source-root>", file=sys.stderr)
        return 2
    missing = unresolved_imports(Path(argv[0]))
    for module, where in missing:
        print(f"{module}  {where}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
