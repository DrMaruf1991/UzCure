"""Resolve only the committed release's exact engine revision; never use a branch tip."""
import argparse
import json
from pathlib import Path
import re
import subprocess


def resolve(repo: Path) -> str:
    result = subprocess.run(['git', '-C', str(repo), 'show', 'HEAD:ops/releases/prod-release-template.json'],
                            capture_output=True, text=True, check=True)
    template = json.loads(result.stdout)
    if template.get('target_environment') != 'prod':
        raise ValueError('A committed production release template is required')
    revision = template.get('pinned_engine_commit')
    if not isinstance(revision, str) or not re.fullmatch('[0-9a-f]{40}', revision):
        raise ValueError('Exact 40-hex pinned_engine_commit is required')
    return revision


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo-root', type=Path, required=True)
    print('engine_commit=' + resolve(parser.parse_args().repo_root))
