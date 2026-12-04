#!/usr/bin/env python3
"""
Find the latest (head) migrations that should be applied
"""
import re
import sys
from pathlib import Path

# Reuse the single AST-based parser so multi-line down_revision tuples
# (merge migrations) are read correctly instead of producing phantom heads.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_migrations import parse_migration_file as _parse_revision  # noqa: E402

def parse_migration_file(filepath):
    revision, down_revision = _parse_revision(filepath)

    with open(filepath, "r", encoding="utf-8") as f:
        content = f.read()

    # Create date (single-line; regex is safe here)
    date_match = re.search(r"Create Date:\s*(.+?)$", content, re.MULTILINE)
    create_date = date_match.group(1).strip() if date_match else "Unknown"

    # Description (first line of the module docstring)
    desc_match = re.search(r'^"""(.+?)"""', content, re.DOTALL)
    description = desc_match.group(1).strip() if desc_match else "No description"
    description = description.split("\n")[0]

    return revision, down_revision, create_date, description

def build_graph(versions_dir):
    """Build directed graph of migrations"""
    migrations = {}
    children = {}  # reverse graph: parent -> [children]
    
    for filepath in sorted(versions_dir.glob('*.py')):
        if filepath.name == '__init__.py':
            continue
        
        revision, down_revision, create_date, description = parse_migration_file(filepath)
        
        if not revision:
            continue
        
        migrations[revision] = {
            'file': filepath.name,
            'down_revision': down_revision,
            'create_date': create_date,
            'description': description
        }
        
        # Build reverse graph
        if down_revision:
            parents = down_revision if isinstance(down_revision, list) else [down_revision]
            for parent in parents:
                if parent not in children:
                    children[parent] = []
                children[parent].append(revision)
    
    return migrations, children

def find_heads(migrations, children):
    """Find all heads (migrations with no children)"""
    all_revisions = set(migrations.keys())
    has_children = set(children.keys())
    heads = all_revisions - has_children
    return heads

def get_path_to_root(revision, migrations, max_depth=10):
    """Get path from revision to root"""
    path = [revision]
    current = revision
    depth = 0
    
    while depth < max_depth:
        down = migrations.get(current, {}).get('down_revision')
        if not down:
            break
        
        # If merge, take first parent
        parent = down[0] if isinstance(down, list) else down
        path.append(parent)
        current = parent
        depth += 1
        
        if parent not in migrations:
            path.append(f"<missing: {parent}>")
            break
    
    return path

def main():
    # Force UTF-8 so the emoji output below can't crash a non-UTF-8
    # (e.g. cp1251) Windows console.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    # Resolve relative to this script so it works from any CWD (repo root or backend/).
    versions_dir = Path(__file__).resolve().parent.parent / "alembic" / "versions"
    
    migrations, children = build_graph(versions_dir)
    heads = find_heads(migrations, children)
    
    print("🔝 HEAD MIGRATIONS (latest, should be applied):")
    print("=" * 100)
    
    for head in sorted(heads):
        data = migrations[head]
        print(f"\n📌 {head}")
        print(f"   File: {data['file']}")
        print(f"   Date: {data['create_date']}")
        print(f"   Desc: {data['description']}")
        
        # Show path to root (first 5 steps)
        path = get_path_to_root(head, migrations, max_depth=5)
        print(f"   Path: {' <- '.join(path[:5])}")
        if len(path) > 5:
            print(f"         ... (continues {len(path) - 5} more)")
    
    print("\n" + "=" * 100)
    print("\n💡 RECOMMENDATION:")
    print(f"   You have {len(heads)} head migrations.")
    
    if not heads:
        print("   No heads found - is the migrations path correct, or are there any migrations?")
    elif len(heads) > 1:
        print("   ⚠️  Multiple heads detected! You should create a merge migration:")
        print("\n   Command:")
        print(f"   alembic merge -m \"merge all heads\" {' '.join(sorted(heads))}")
    else:
        print("   ✅ Single head - this is good!")
        print(f"   Current head: {list(heads)[0]}")
    
    print("\n📊 Migration Stats:")
    print(f"   Total migrations: {len(migrations)}")
    print(f"   Merge migrations: {sum(1 for m in migrations.values() if isinstance(m['down_revision'], list))}")
    print(f"   Head migrations: {len(heads)}")

if __name__ == '__main__':
    main()
