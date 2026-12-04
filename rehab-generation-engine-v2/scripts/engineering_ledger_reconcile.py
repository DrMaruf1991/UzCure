"""One-time reconciliation of engineering-ledger rows written before the 2026-10-17 settlement rule.

Before that rule (engineering_spend_budget.settle), a finalised call with unknown usage (a
timeout, an aborted stream) stayed `reserved` forever and a request the vendor rejected before
generating (HTTP 400/422) was charged in full: on staging twelve such rows ($22.77 of the $40
rolling authorization) refused the day's first author calls. This script applies the corrected
rule to rows that already exist, exactly as the settlement would have at the call's end:

* a `reserved` row whose identity names a call the vendor rejected (`llm:<job>:<ledger row>` with
  `error_class` BadRequestError/UnprocessableEntityError in `plan_generation_calls`) -> `unsent`,
  charge 0 (proven-unsent work);
* every other `reserved` row older than the hard execution guardrail -> `unknown`, charge
  unchanged (the whole reservation, never less), settled at the row's creation plus the guardrail
  (the latest instant the call can have ended), so it counts for 24 h from there like every charge.

A row younger than the guardrail may still be in flight and is left alone. Nothing is deleted;
the previous state of every changed row is printed as the receipt. Dry run by default.

    python scripts/engineering_ledger_reconcile.py --ledger <path> --scope <scope> [--apply]
"""
from __future__ import annotations

import argparse
import sqlite3
import time

GUARDRAIL_SECONDS = 360  # the hard execution guardrail (owner, 2026-10-16): no call outlives it
REJECTED_CLASSES = ("BadRequestError", "UnprocessableEntityError")


def rejected_identities(scope_rows: list[tuple]) -> set[str]:
    """Identities whose ledger call row says the vendor rejected the request (needs the app DB)."""
    try:
        from app.db.database import SessionLocal
        from app.models.plan_generation_call import PlanGenerationCall as C
    except Exception:  # pragma: no cover - the ledger alone (tests, a host without the app)
        return set()
    wanted = {}
    for identity, *_ in scope_rows:
        parts = identity.split(":")
        if len(parts) == 3 and parts[0] == "llm" and parts[2].isdigit():
            wanted[int(parts[2])] = identity
    if not wanted:
        return set()
    with SessionLocal() as db:
        rows = db.query(C.id, C.outcome, C.error_class).filter(C.id.in_(list(wanted))).all()
    return {wanted[row_id] for row_id, outcome, error_class in rows
            if outcome == "provider_error" and error_class in REJECTED_CLASSES}


def plan(db: sqlite3.Connection, scope: str, *, now: float, rejected: set[str] | None = None) -> list[dict]:
    rows = db.execute("SELECT identity, reserved, charge, state, created FROM reservations WHERE scope=? AND state='reserved' ORDER BY created",
                      (scope,)).fetchall()
    rejected = rejected if rejected is not None else rejected_identities(rows)
    changes = []
    for identity, reserved, charge, state, created in rows:
        if identity in rejected:
            changes.append({"identity": identity, "from": state, "to": "unsent", "charge_before": charge, "charge_after": 0,
                            "settled": created + GUARDRAIL_SECONDS, "created": created})
        elif now - created > GUARDRAIL_SECONDS:
            changes.append({"identity": identity, "from": state, "to": "unknown", "charge_before": charge, "charge_after": charge,
                            "settled": created + GUARDRAIL_SECONDS, "created": created})
    return changes


def apply(db: sqlite3.Connection, scope: str, changes: list[dict]) -> None:
    db.execute("BEGIN IMMEDIATE")
    for change in changes:
        cur = db.execute("UPDATE reservations SET state=?, charge=?, settled=? WHERE scope=? AND identity=? AND state='reserved'",
                         (change["to"], change["charge_after"], change["settled"], scope, change["identity"]))
        if cur.rowcount != 1:
            db.rollback()
            raise SystemExit(f"refusing: {change['identity']} changed under us")
    db.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    now = time.time()
    db = sqlite3.connect(args.ledger, timeout=5)
    changes = plan(db, args.scope, now=now)
    for change in changes:
        print(f"{change['identity']:48s} {change['from']} -> {change['to']:8s} charge {change['charge_before']/1e6:.6f} -> {change['charge_after']/1e6:.6f} "
              f"created {time.strftime('%FT%TZ', time.gmtime(change['created']))} counted until {time.strftime('%FT%TZ', time.gmtime(change['settled'] + 86400))}")
    freed = sum(c["charge_before"] - c["charge_after"] for c in changes) / 1e6
    print(f"{len(changes)} rows; refunded now {freed:.6f} USD; " + ("APPLIED" if args.apply else "dry run (add --apply)"))
    if args.apply and changes:
        apply(db, args.scope, changes)


if __name__ == "__main__":
    main()
