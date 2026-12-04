#!/usr/bin/env python3
"""Print a policy bundle's approval hash, and what differs from another bundle.

    python scripts/policy_bundle_hash.py policy_bundles/<bundle>.json
    python scripts/policy_bundle_hash.py <signed>.json --against policy_bundles/<draft>.json

`policy_hash=` is exactly the value PLAN_V3_APPROVED_POLICY_HASH must hold:
bundle_from_payload(json).policy_hash() (app/features/plan_generation/policy/
bundle.py:209-212). It covers the PARSED fields only, so a top-level key the
loader drops (for example `_privacy_note`) is not signed; such keys are listed.
Without --against, the diff is against $PLAN_V3_POLICY_BUNDLE when that is set,
which is the variable the running app reads.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.features.plan_generation.policy.bundle import (  # noqa: E402
    VersionedPolicyBundle,
    bundle_from_payload,
)

_SIGNED_FIELDS = frozenset(VersionedPolicyBundle.__dataclass_fields__)


def _shown(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def diff(before: dict, after: dict) -> list[str]:
    """Field-by-field, over the canonical payload the hash is computed from."""
    old = bundle_from_payload(before).canonical_payload()
    new = bundle_from_payload(after).canonical_payload()
    lines: list[str] = []
    for key in sorted(set(old) | set(new)):
        a, b = old.get(key), new.get(key)
        if a == b:
            continue
        if isinstance(a, dict) and isinstance(b, dict):
            for sub in sorted(set(a) | set(b)):
                if a.get(sub) != b.get(sub):
                    lines.append(f"{key}.{sub}: {_shown(a.get(sub))} -> {_shown(b.get(sub))}")
        else:
            lines.append(f"{key}: {_shown(a)} -> {_shown(b)}")
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("bundle", type=Path)
    ap.add_argument("--against", type=Path, help="bundle to diff against")
    args = ap.parse_args(argv)

    payload = json.loads(args.bundle.read_text(encoding="utf-8"))
    bundle = bundle_from_payload(payload)
    print(f"policy_hash={bundle.policy_hash()}")
    print(f"policy_version={bundle.policy_version}")
    print(f"effective_date={bundle.effective_date.isoformat()}")
    print(f"approved_by={bundle.approved_by}")
    unsigned = sorted(set(payload) - _SIGNED_FIELDS)
    if unsigned:
        print(f"not_covered_by_hash={unsigned}")

    if args.against:
        reference = args.against.read_text(encoding="utf-8")
    else:
        reference = os.environ.get("PLAN_V3_POLICY_BUNDLE", "")
    if reference:
        changes = diff(json.loads(reference), payload)
        print(f"changed_fields={len(changes)}")
        for line in changes:
            print(f"  {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
