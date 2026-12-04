#!/usr/bin/env python3
"""
Migration Chain Validator
Checks Alembic migration files for broken chains and missing files
"""
import ast
import sys
from pathlib import Path

def _coerce_revision_literal(node):
    """Evaluate a revision / down_revision literal node.

    Accepts a string, ``None``, or a tuple/list of strings; tuples are
    normalised to lists so downstream ``isinstance(..., list)`` checks treat
    merge migrations consistently. Non-literal expressions yield ``None``.
    """
    try:
        value = ast.literal_eval(node)
    except (ValueError, SyntaxError, TypeError):
        return None
    if isinstance(value, tuple):
        value = list(value)
    return value


def parse_migration_file(filepath):
    """Extract revision ID and down_revision from a migration file.

    Parses the module with :mod:`ast` (not line-anchored regex) so that
    multi-line ``down_revision`` tuples used by merge migrations are read
    correctly. Returns ``(revision, down_revision)`` where ``down_revision``
    is ``None``, a single revision string, or a list of strings for merges.
    """
    with open(filepath, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read())

    revision = None
    down_revision = None
    for node in tree.body:  # module-level assignments only
        if isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names = [node.target.id]
            value = node.value
        else:
            continue
        if value is None:
            continue
        if "revision" in names:
            revision = _coerce_revision_literal(value)
        if "down_revision" in names:
            down_revision = _coerce_revision_literal(value)

    return revision, down_revision

def main():
    # Windows consoles often default to a non-UTF-8 codepage (e.g. cp1251) that
    # cannot encode the status emojis below; force UTF-8 so output never crashes.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    repo_root = Path(__file__).resolve().parent.parent
    versions_dir = repo_root / 'alembic' / 'versions'

    if not versions_dir.exists():
        print(f"❌ Error: {versions_dir} not found")
        return
    
    # Alembic 1.6+ auto-widens alembic_version.version_num as needed; cap at 64
    # (PostgreSQL identifier max) to keep IDs reasonable, not at 32.
    max_revision_len = 64
    migrations = {}
    all_revisions = set()
    all_dependencies = set()
    
    print("🔍 Scanning migration files...")
    print("=" * 80)
    
    # Parse all migrations
    for filepath in sorted(versions_dir.glob('*.py')):
        if filepath.name == '__init__.py':
            continue
        
        revision, down_revision = parse_migration_file(filepath)
        
        if not revision:
            print(f"⚠️  WARNING: No revision found in {filepath.name}")
            continue
        
        migrations[revision] = {
            'file': filepath.name,
            'down_revision': down_revision
        }
        all_revisions.add(revision)
        
        # Track dependencies
        if down_revision:
            if isinstance(down_revision, list):
                all_dependencies.update(down_revision)
            else:
                all_dependencies.add(down_revision)
    
    print(f"✅ Found {len(migrations)} migration files")
    print()

    # Validate revision ID lengths for alembic_version.version_num (varchar(32) in existing DBs)
    too_long_revisions = [
        (rev, data["file"]) for rev, data in migrations.items() if len(rev) > max_revision_len
    ]
    if too_long_revisions:
        print(f"❌ INVALID REVISION IDS: {len(too_long_revisions)} longer than {max_revision_len} chars:")
        for rev, filename in sorted(too_long_revisions):
            print(f"  - {rev} ({len(rev)}): {filename}")
        print()
    else:
        print(f"✅ All revision IDs are <= {max_revision_len} chars")
        print()
    
    # Find broken chains
    print("🔗 Checking migration chain...")
    print("=" * 80)
    
    missing_parents = all_dependencies - all_revisions - {None}
    
    if missing_parents:
        print(f"❌ BROKEN CHAIN: {len(missing_parents)} missing parent migrations:")
        for parent in sorted(missing_parents):
            # Find which migrations reference this missing parent
            children = [
                f"{rev} ({migrations[rev]['file']})"
                for rev, data in migrations.items()
                if data['down_revision'] == parent or 
                   (isinstance(data['down_revision'], list) and parent in data['down_revision'])
            ]
            print(f"  - Missing: {parent}")
            print(f"    Referenced by: {', '.join(children)}")
        print()
    else:
        print("✅ No missing parent migrations")
        print()
    
    # Find orphaned migrations (not referenced by anyone)
    referenced_revisions = set()
    for data in migrations.values():
        down = data['down_revision']
        if down:
            if isinstance(down, list):
                referenced_revisions.update(down)
            else:
                referenced_revisions.add(down)
    
    # Root migrations have down_revision = None
    root_migrations = [
        (rev, data) for rev, data in migrations.items() 
        if data['down_revision'] is None
    ]
    
    orphans = all_revisions - referenced_revisions
    # Remove root migrations from orphans (they're supposed to be unreferenced)
    orphans = orphans - {rev for rev, _ in root_migrations}
    
    if len(root_migrations) > 1:
        print(f"⚠️  WARNING: {len(root_migrations)} root migrations (expected 1):")
        for rev, data in root_migrations:
            print(f"  - {rev}: {data['file']}")
        print()
    elif len(root_migrations) == 1:
        print(f"✅ Root migration: {root_migrations[0][1]['file']}")
        print()
    
    if orphans:
        print(f"⚠️  WARNING: {len(orphans)} head migrations (not referenced by others):")
        for rev in sorted(orphans):
            print(f"  - {rev}: {migrations[rev]['file']}")
        print()
    
    # Find merge migrations
    merge_migrations = [
        (rev, data) for rev, data in migrations.items()
        if isinstance(data['down_revision'], list) and len(data['down_revision']) > 1
    ]
    
    if merge_migrations:
        print(f"🔀 Found {len(merge_migrations)} merge migrations:")
        for rev, data in merge_migrations:
            print(f"  - {rev}: {data['file']}")
            print(f"    Merges: {', '.join(data['down_revision'])}")
        print()
    
    # Summary
    print("=" * 80)
    print("📊 SUMMARY:")
    print(f"  Total migrations: {len(migrations)}")
    print(f"  Root migrations: {len(root_migrations)}")
    print(f"  Head migrations: {len(orphans)}")
    print(f"  Merge migrations: {len(merge_migrations)}")
    print(f"  Missing parents: {len(missing_parents)}")
    
    if missing_parents or too_long_revisions:
        print()
        print("❌ MIGRATION CHAIN IS BROKEN!")
        print("   Fix missing migrations, long revision IDs, or update down_revision references")
        return 1
    else:
        print()
        print("✅ MIGRATION CHAIN IS VALID")
        return 0

if __name__ == '__main__':
    exit(main())
