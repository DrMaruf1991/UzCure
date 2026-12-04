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

    python scripts/policy_bundle_hash.py <bundle>.json --check

`--check` runs exactly the approval checks a real deployment (DEPLOYMENT_CLASS
staging/production) applies at boot besides the hash itself
(configured_policy.approval_problems: no draft/pending/fixture metadata,
effective date reached, a valid execution contract) and exits 1 on any problem,
so a bundle is never signed and then refused at startup.

SIGNING PROCEDURE (S1/ENV-1; real deployments run only a signed bundle):
  1. The owner reviews the candidate field by field against the bundle staging
     runs today:
       python scripts/policy_bundle_hash.py policy_bundles/<candidate>.json            --against policy_bundles/<running>.json
  2. The approving clinician replaces `approved_by` with their full name
     (the candidate ships "PENDING owner approval ..." so it cannot run unsigned).
  3. `--check` must print `approval_problems=0`; it prints `policy_hash=`.
  4. The deployment's app.env carries PLAN_V3_POLICY_BUNDLE=<the exact JSON,
     one line> and PLAN_V3_APPROVED_POLICY_HASH=<policy_hash>, together with
     DEPLOYMENT_CLASS. Any later edit changes the hash and the process refuses
     the bundle until it is approved again.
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
    ap.add_argument(
        "--check", action="store_true", help="run the boot-time approval checks; exit 1 on a problem"
    )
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
    if args.check:
        from app.features.plan_generation.infrastructure.configured_policy import (
            approval_problems,
        )
        from app.features.plan_generation.policy.execution_contract import ExecutionContract

        problems = approval_problems(bundle)
        print(f"approval_problems={len(problems)}")
        for problem in problems:
            print(f"  {problem}")
        if not any("execution contract" in problem for problem in problems):
            contract = ExecutionContract.from_bundle(bundle)
            print(
                "execution_contract="
                f"doctor_proposals={contract.doctor_proposals} "
                f"minimum_evidence={contract.minimum_evidence} "
                f"repair_operations={contract.repair_operations} "
                f"explicit_need_states={contract.explicit_need_states}"
            )
        return 1 if problems else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
