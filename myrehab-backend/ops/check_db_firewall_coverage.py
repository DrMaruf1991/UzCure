#!/usr/bin/env python3
"""Reconcile the production Postgres firewall against App Service egress.

WHY THIS EXISTS. The server carried two `0.0.0.0 -> 0.0.0.0` rules
(`allow-azure` and `AllowAllAzureServicesAndResourcesWithinAzureIps_2026-7-2`),
which in Azure Postgres means "any resource in ANY Azure tenant", not "my app".
Removing them looked like pure cleanup. It was not: the explicit rules covered
only 31 of the App Service's 32 possible outbound IPs, so the wildcard was
LOAD-BEARING. Deleting it would have taken the database offline for whichever
instance happened to egress from the uncovered address.

That is the failure this gate reproduces. Coverage was never reconciled against
the real egress set, so nobody could tell a redundant rule from a load-bearing
one by looking.

Closing that hole moved the risk rather than removing it. `possibleOutboundIp
Addresses` is not stable — it changes on plan scale, SKU change, and platform
maintenance. The wildcard used to absorb that drift silently; explicit rules do
not. So the pinned set needs a watcher, or the next scale operation is an outage
whose cause is three weeks upstream of the symptom.

Two failure directions, both real, both checked:

  UNCOVERED  an outbound IP with no rule  -> database unreachable from it
  BROAD      a rule spanning foreign space -> anyone in Azure can reach the DB

Prints names and addresses only. Firewall rules are not secrets, but the
connection string this protects is, and it is never read here.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import shutil
import subprocess
import sys
from typing import Iterable, NamedTuple

RESOURCE_GROUP = "rg-myrehab"
PG_SERVER = "myrehab-pg"
APP_SERVICE = "myrehab-api"

#: A rule wider than this many addresses is reported even if it is not 0.0.0.0.
#: /24 is already far wider than any App Service egress justification, and the
#: point of the gate is to make "why is this open?" answerable.
MAX_REASONABLE_RULE_SIZE = 256


class Rule(NamedTuple):
    name: str
    start: str
    end: str

    @property
    def size(self) -> int:
        try:
            lo = int(ipaddress.IPv4Address(self.start))
            hi = int(ipaddress.IPv4Address(self.end))
        except ipaddress.AddressValueError:
            return 0
        return max(0, hi - lo + 1)


def covers(rule: Rule, ip: str) -> bool:
    """Is `ip` inside this rule's inclusive range?

    Compared as integers, not strings. String comparison would call
    "51.12.73.9" greater than "51.12.73.225" and silently report a covered
    address as uncovered — the exact class of bug that makes a gate worse than
    no gate, because it trains you to ignore it.
    """
    try:
        addr = int(ipaddress.IPv4Address(ip))
        lo = int(ipaddress.IPv4Address(rule.start))
        hi = int(ipaddress.IPv4Address(rule.end))
    except ipaddress.AddressValueError:
        return False
    return lo <= addr <= hi


def uncovered(outbound_ips: Iterable[str], rules: Iterable[Rule]) -> list[str]:
    """Outbound IPs no rule admits. Non-empty means an outage is one scale away."""
    rules = list(rules)
    return sorted(
        {ip for ip in outbound_ips if not any(covers(r, ip) for r in rules)},
        key=lambda s: int(ipaddress.IPv4Address(s)),
    )


def overly_broad(rules: Iterable[Rule]) -> list[tuple[Rule, str]]:
    """Rules that admit more than this application.

    `0.0.0.0 -> 0.0.0.0` is Azure's "allow all Azure services" sentinel and is
    called out by name, because its size (1) makes it look like the narrowest
    rule on the server when it is by far the widest.
    """
    out: list[tuple[Rule, str]] = []
    for r in rules:
        if r.start == "0.0.0.0" and r.end == "0.0.0.0":
            out.append((r, "allow-all-Azure sentinel: any resource in ANY Azure tenant"))
        elif r.size > MAX_REASONABLE_RULE_SIZE:
            out.append((r, f"spans {r.size} addresses (> {MAX_REASONABLE_RULE_SIZE})"))
    return out


# ── live probe ──────────────────────────────────────────────────────────────


class AzMissing(RuntimeError):
    """azure-cli is not installed — nothing to check, a legitimate skip."""


def _az(*args: str) -> object:
    # Resolve to the real executable. On Windows `az` is `az.cmd`, a batch file
    # that CreateProcess cannot launch from a bare name: subprocess raises
    # WinError 2 even though the CLI is installed and working. Passing the
    # resolved path is what makes this work on both platforms.
    exe = shutil.which("az")
    if not exe:
        raise AzMissing("azure-cli not found")
    proc = subprocess.run(
        [exe, *args, "-o", "json"], capture_output=True, text=True, timeout=180
    )
    if proc.returncode != 0:
        raise RuntimeError(f"az {' '.join(args)} failed: {proc.stderr.strip()[:300]}")
    return json.loads(proc.stdout or "null")


def fetch_live() -> tuple[list[str], list[Rule]]:
    app = _az("webapp", "show", "-g", RESOURCE_GROUP, "-n", APP_SERVICE)
    ips = sorted(
        {ip.strip() for ip in (app or {}).get("possibleOutboundIpAddresses", "").split(",") if ip.strip()}
    )
    raw = _az(
        "postgres", "flexible-server", "firewall-rule", "list",
        "--resource-group", RESOURCE_GROUP, "--server-name", PG_SERVER,
    )
    rules = [Rule(r["name"], r["startIpAddress"], r["endIpAddress"]) for r in (raw or [])]
    return ips, rules


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--allow-broad",
        action="store_true",
        help="report broad rules without failing (for a migration window only)",
    )
    args = ap.parse_args()

    try:
        ips, rules = fetch_live()
    except AzMissing:
        # No CLI at all: the ordinary CI case. Nothing to assert, so skip.
        print("db-firewall-coverage SKIPPED — azure-cli not installed")
        return 0
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        if "az login" in msg or "AADSTS" in msg or "credentials" in msg.lower():
            print("db-firewall-coverage SKIPPED — not authenticated to Azure")
            return 0
        # Anything else is a fault in this gate or in the query, and must NOT be
        # reported as a pass. The first version of this script swallowed a
        # WinError 2 here and printed a clean skip while checking nothing — a
        # gate that passes when it did not run is worse than no gate.
        print(f"db-firewall-coverage ERRORED — check did not run: {msg}")
        return 2

    gaps = uncovered(ips, rules)
    broad = overly_broad(rules)

    print(f"outbound IPs: {len(ips)}   firewall rules: {len(rules)}")

    failed = False
    if gaps:
        failed = True
        print("\nUNCOVERED OUTBOUND IPs — the database is unreachable from these:")
        for ip in gaps:
            print(f"  {ip}")
        print("\nAdd a rule per address BEFORE the next deploy or restart.")

    if broad:
        print("\nOVERLY BROAD RULES:")
        for r, why in broad:
            print(f"  {r.name}  {r.start} -> {r.end}")
            print(f"      {why}")
        if not args.allow_broad:
            failed = True
            print("\nScope these to the addresses that need them, or delete them.")
            print("Verify coverage is complete FIRST — a broad rule may be the")
            print("only thing keeping an uncovered instance connected.")

    if failed:
        print("\ndb-firewall-coverage FAILED")
        return 1

    print("db-firewall-coverage OK — full coverage, no broad grants")
    return 0


if __name__ == "__main__":
    sys.exit(main())
