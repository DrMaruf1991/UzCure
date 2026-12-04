"""Build guarded corrections from paired immutable exports; never connects to a DB."""
import argparse
from collections import Counter
import hashlib
from itertools import zip_longest
import json
from pathlib import Path
if __package__:
    from .transaction import make_patch
else:
    from transaction import make_patch


def file_hash(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--before', type=Path, required=True)
    p.add_argument('--candidate', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    if args.output.exists():
        raise RuntimeError('Refusing to replace an existing correction artifact')
    counts = Counter()
    fields = Counter()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.before.open(encoding='utf8') as old, args.candidate.open(encoding='utf8') as new, args.output.open('x', encoding='utf8', newline='\n') as out:
        for left, right in zip_longest(old, new):
            if left is None or right is None:
                raise RuntimeError('Row population differs')
            before, after = json.loads(left), json.loads(right)
            patch = make_patch(before, after)
            counts['total'] += 1
            if patch['changes']:
                out.write(json.dumps(patch, ensure_ascii=False, separators=(',', ':'))+'\n')
                counts['changed'] += 1
                counts['changed_'+before['approval_status']] += 1
                fields.update(patch['changes'].keys())
    report = {'status': 'candidate_requires_clinical_release_clearance', 'counts': dict(counts),
              'changed_fields': dict(fields), 'before_sha256': file_hash(args.before),
              'candidate_sha256': file_hash(args.candidate), 'patches_sha256': file_hash(args.output)}
    args.output.with_suffix('.manifest.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
