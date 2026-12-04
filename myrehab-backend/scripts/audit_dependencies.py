"""Dependency vulnerability audit — the check CI ran until CI stopped running.

`.github/workflows/ci.yml` runs `pip-audit -r requirements.txt` on every push.
GitHub Actions is unpaid, so that has produced nothing for weeks, and the
pre-deploy gate did not replace it: between the two, dependency scanning
stopped happening at all. The gap surfaced h2==4.1.0 carrying four advisories.

Two deliberate differences from the pip-audit invocation it replaces:

  * it audits what is INSTALLED (importlib.metadata), not what requirements.txt
    pins. Transitive packages are the majority of the tree and most of them are
    unpinned, so auditing the pin list alone would have skipped them.
  * it queries OSV directly rather than shelling out to pip-audit. pip-audit
    resolves the requirement set even under --no-deps, and that resolution
    fails on this project: psycopg2-binary has no wheel for newer Pythons and
    building it needs pg_config. The audit could therefore never run on a
    machine without PostgreSQL headers — a check that cannot execute is worse
    than no check, because it reads as green.

Exit status is 1 when any advisory is found, so a caller can gate on it.
"""

from __future__ import annotations

import importlib.metadata as metadata
import json
import sys
import urllib.error
import urllib.request

OSV_BATCH = "https://api.osv.dev/v1/querybatch"
OSV_VULN = "https://api.osv.dev/v1/vulns/"


def _post(url: str, payload: dict, timeout: int = 120):
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
    )
    return json.load(urllib.request.urlopen(request, timeout=timeout))


def installed_packages() -> list[tuple[str, str]]:
    seen: dict[str, str] = {}
    for dist in metadata.distributions():
        name = dist.metadata["Name"]
        if name and dist.version:
            seen[name] = dist.version
    return sorted(seen.items())


def fixed_versions(vuln: dict) -> set[str]:
    return {
        event["fixed"]
        for affected in vuln.get("affected", [])
        for rng in affected.get("ranges", [])
        for event in rng.get("events", [])
        if "fixed" in event
    }


def main() -> int:
    packages = installed_packages()
    if not packages:
        print("dependency audit: found no installed packages — refusing to report green")
        return 1

    queries = [{"package": {"name": n, "ecosystem": "PyPI"}, "version": v} for n, v in packages]
    try:
        results = _post(OSV_BATCH, {"queries": queries})["results"]
    except (urllib.error.URLError, TimeoutError, KeyError) as exc:
        # An unreachable advisory database is an unknown, not a pass.
        print(f"dependency audit: could not reach OSV ({exc}) — treating as a failure")
        return 1

    hits: dict[tuple[str, str], list[str]] = {}
    for (name, version), result in zip(packages, results):
        for vuln in result.get("vulns") or []:
            hits.setdefault((name, version), []).append(vuln["id"])

    print(f"dependency audit: {len(packages)} installed packages checked against OSV")
    if not hits:
        print("dependency audit: no known advisories")
        return 0

    for (name, version), ids in sorted(hits.items()):
        detail = json.load(urllib.request.urlopen(f"{OSV_VULN}{ids[0]}", timeout=60))
        severity = detail.get("database_specific", {}).get("severity") or (
            detail.get("severity") or [{}]
        )[0].get("score", "")
        fixed = ", ".join(sorted(fixed_versions(detail))) or "no fix published"
        print(f"\n  {name}=={version}")
        print(f"    {', '.join(ids)}")
        print(f"    severity: {severity or 'n/a'}   fixed in: {fixed}")
        print(f"    {detail.get('summary', '(no summary)')}")

    print(f"\ndependency audit: {len(hits)} package(s) carry advisories")
    return 1


if __name__ == "__main__":
    sys.exit(main())
