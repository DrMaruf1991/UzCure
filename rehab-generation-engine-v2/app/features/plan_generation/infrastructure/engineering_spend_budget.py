"""Engineering-only rolling authorization, separate from patient admission.

Mount ONE persistent SQLite file into every worker of the dedicated preview /
evaluation service and set ENGINEERING_SPEND_LEDGER and ENGINEERING_SPEND_SCOPE.
The scope must survive cases, restarts and releases. An ordinary preview API
job is covered because enforcement is at the provider boundary, not its route.
This file must not live in an ephemeral container or on a network filesystem.
Multi-host evaluation requires a shared database implementation instead.

Initialization never assumes a zero balance. A verified opening amount and
non-secret evidence reference are required before any reservation. Prices are
conservative local estimates, not an invoice guarantee. Unknown work is
charged at its whole reservation and, like every charge, counts for 24 hours
from its settlement (before 2026-10-17 it was held forever; see settle()).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING
import os
from pathlib import Path
import logging
import sqlite3
import time

from .wire_spend_budget import GenerationSpendCapReached

WINDOW_SECONDS = 86400
MAX_AUTHORIZATION_USD = Decimal("40")
logger = logging.getLogger(__name__)


class EngineeringSpendRefused(GenerationSpendCapReached):
    """No paid engineering request was sent; preserve existing budget taxonomy."""


def _micros(value) -> int:
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0:
            raise ValueError
        return int((amount * 1_000_000).to_integral_value(rounding=ROUND_CEILING))
    except (InvalidOperation, ValueError, TypeError, OverflowError) as exc:
        raise EngineeringSpendRefused("Engineering spend requires a known finite nonnegative price") from exc


def configured() -> bool:
    return bool(os.environ.get("ENGINEERING_SPEND_LEDGER") or os.environ.get("ENGINEERING_SPEND_SCOPE"))


def configuration() -> tuple[str, str] | None:
    if not configured():
        return None
    path = os.environ.get("ENGINEERING_SPEND_LEDGER", "")
    scope = os.environ.get("ENGINEERING_SPEND_SCOPE", "")
    if not path or not Path(path).is_absolute() or not scope or len(scope) > 120:
        raise EngineeringSpendRefused("Engineering ledger requires an absolute shared path and stable scope")
    return path, scope


def _connect(path: str):
    # mode=rw: a missing mount cannot silently create an empty new allowance.
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=rw", uri=True, timeout=5)


def initialize(path: str, scope: str, *, cap_usd="40", opening_cost_usd=None,
               proof_reference: str = "", now: float | None = None) -> None:
    """Operator bootstrap only. Existing scopes can never be reset by this API.

    opening_cost_usd is a verified/conservative upper bound for the preceding
    24 hours, not an inferred zero. None creates a deliberately closed scope.
    The opening amount stays charged for a full 24h after this checkpoint.
    """
    cap = _micros(cap_usd)
    if cap > _micros(MAX_AUTHORIZATION_USD) or not scope:
        raise EngineeringSpendRefused("Engineering authorization exceeds the owner's limit")
    opening = None if opening_cost_usd is None else _micros(opening_cost_usd)
    if opening is not None and not proof_reference.strip():
        raise EngineeringSpendRefused("Opening coverage requires an evidence reference")
    with sqlite3.connect(path, timeout=5) as db:
        db.execute("CREATE TABLE IF NOT EXISTS scopes (scope TEXT PRIMARY KEY, cap INTEGER NOT NULL, opening INTEGER, checkpoint REAL NOT NULL, proof TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS reservations (scope TEXT NOT NULL, identity TEXT NOT NULL, reserved INTEGER NOT NULL, charge INTEGER NOT NULL, state TEXT NOT NULL, created REAL NOT NULL, settled REAL, PRIMARY KEY(scope, identity))")
        db.execute("CREATE INDEX IF NOT EXISTS spend_scope_time ON reservations(scope, created)")
        db.execute("INSERT INTO scopes VALUES (?,?,?,?,?)",
                   (scope, cap, opening, time.time() if now is None else now, proof_reference))


@dataclass(frozen=True)
class Reservation:
    path: str
    scope: str
    identity: str


def reserve(identity: str, cost_usd, *, now: float | None = None) -> Reservation | None:
    config = configuration()
    if config is None:
        return None  # ordinary clinic operation; its alert policy is unchanged
    path, scope = config
    amount = _micros(cost_usd)
    stamp = time.time() if now is None else now
    try:
        with _connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT cap,opening,checkpoint FROM scopes WHERE scope=?", (scope,)).fetchone()
            if row is None or row[1] is None:
                raise EngineeringSpendRefused("Engineering opening usage coverage is unknown; no request dispatched")
            cap, opening, checkpoint = row
            if stamp < checkpoint:
                raise EngineeringSpendRefused("Engineering ledger clock precedes its coverage checkpoint")
            if db.execute("SELECT 1 FROM reservations WHERE scope=? AND identity=?", (scope, identity)).fetchone():
                raise EngineeringSpendRefused("Engineering request identity already reserved; duplicate dispatch refused")
            # Pending/unknown rows never age out. Settled charges are counted at
            # settlement time, conservatively covering late provider completion.
            used = db.execute("SELECT COALESCE(SUM(charge),0) FROM reservations WHERE scope=? AND (state='reserved' OR settled>?)",
                              (scope, stamp-WINDOW_SECONDS)).fetchone()[0]
            used += opening if stamp < checkpoint+WINDOW_SECONDS else 0
            if used + amount > cap:
                # Said in the log (staging 2026-10-17: two author calls refused silently,
                # the jobs reading "processing limit"; $27.6 of the $40 were reservations
                # of timed-out calls that no settlement had ever closed).
                logger.warning("engineering_spend_refused scope=%s identity=%s used_usd=%.4f amount_usd=%.4f cap_usd=%.2f",
                               scope, identity, used / 1_000_000, amount / 1_000_000, cap / 1_000_000)
                raise EngineeringSpendRefused("Engineering rolling 24-hour authorization exhausted; no request dispatched")
            db.execute("INSERT INTO reservations VALUES (?,?,?,?,?,?,NULL)",
                       (scope, identity, amount, amount, "reserved", stamp))
        return Reservation(path, scope, identity)
    except sqlite3.Error as exc:
        raise EngineeringSpendRefused("Engineering ledger unavailable; no request dispatched") from exc


def settle(reservation: Reservation | None, cost_usd=None, *, never_sent=False,
           now: float | None = None) -> None:
    """Unknown usage is charged at its full reservation. Only proven-unsent work refunds.

    A reported amount above the estimate is recorded in full; future work is
    refused when the total exceeds authorization. It is never hidden/clamped.
    Unknown usage (a timeout, an aborted stream) is settled as `unknown` at the
    whole reservation, counted like every charge for 24 hours from its
    settlement: before 2026-10-17 it stayed `reserved` forever, and twelve such
    rows ($27.6) had consumed the staging authorization (two author calls
    refused on the day's first run).
    """
    if reservation is None:
        return
    unknown = cost_usd is None and not never_sent
    amount = None if unknown else 0 if never_sent else _micros(cost_usd)
    with _connect(reservation.path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT charge,state FROM reservations WHERE scope=? AND identity=?",
                         (reservation.scope, reservation.identity)).fetchone()
        if row is None:
            raise EngineeringSpendRefused("Engineering reservation missing during settlement")
        if row[1] != "reserved":
            if amount is not None and row[0] != amount:
                raise EngineeringSpendRefused("Conflicting engineering settlement")
            return
        db.execute("UPDATE reservations SET charge=?,state=?,settled=? WHERE scope=? AND identity=?",
                   (row[0] if unknown else amount, "unknown" if unknown else "unsent" if never_sent else "settled",
                    time.time() if now is None else now, reservation.scope, reservation.identity))


def existing(identity: str) -> Reservation | None:
    config = configuration()
    if config is None:
        return None
    path, scope = config
    with _connect(path) as db:
        found = db.execute("SELECT 1 FROM reservations WHERE scope=? AND identity=?", (scope, identity)).fetchone()
    return Reservation(path, scope, identity) if found else None


def require_engineering_configuration() -> None:
    """Real evaluation dispatch cannot treat an absent guard as clinic policy."""
    if configuration() is None:
        raise EngineeringSpendRefused("Paid evaluation requires the shared engineering spend guard")


def verify_opening(path: str, scope: str, *, opening_cost_usd, proof_reference: str,
                   now: float | None = None) -> None:
    """Record operator-obtained coverage once; never reset an active allowance."""
    amount = _micros(opening_cost_usd)
    if not proof_reference.strip():
        raise EngineeringSpendRefused("Opening coverage requires an evidence reference")
    with _connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT opening FROM scopes WHERE scope=?", (scope,)).fetchone()
        used = db.execute("SELECT 1 FROM reservations WHERE scope=? LIMIT 1", (scope,)).fetchone()
        if row is None or row[0] is not None or used:
            raise EngineeringSpendRefused("Opening verification cannot reset an existing authorization")
        db.execute("UPDATE scopes SET opening=?,checkpoint=?,proof=? WHERE scope=?",
                   (amount, time.time() if now is None else now, proof_reference, scope))


def status(path: str, scope: str, *, now: float | None = None) -> dict:
    stamp = time.time() if now is None else now
    with _connect(path) as db:
        row = db.execute("SELECT cap,opening,checkpoint,proof FROM scopes WHERE scope=?", (scope,)).fetchone()
        if row is None:
            raise EngineeringSpendRefused("Engineering authorization is not initialized")
        cap, opening, checkpoint, proof = row
        reserved, settled = db.execute(
            "SELECT COALESCE(SUM(CASE WHEN state='reserved' OR (state='unknown' AND settled>?) THEN charge ELSE 0 END),0),"
            "COALESCE(SUM(CASE WHEN state IN ('settled','unsent') AND settled>? THEN charge ELSE 0 END),0) "
            "FROM reservations WHERE scope=?", (stamp-WINDOW_SECONDS, stamp-WINDOW_SECONDS, scope)).fetchone()
    active_opening = opening if opening is not None and stamp < checkpoint+WINDOW_SECONDS else 0
    return {"scope": scope, "coverage_verified": opening is not None, "proof_reference": proof,
            "cap_usd": cap/1_000_000, "reserved_unknown_usd": reserved/1_000_000,
            "settled_estimate_usd": settled/1_000_000,
            "opening_upper_bound_usd": None if opening is None else active_opening/1_000_000,
            "remaining_usd": None if opening is None else max(0, cap-reserved-settled-active_opening)/1_000_000}


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description="Engineering spend ledger; no provider requests")
    parser.add_argument("action", choices=("initialize", "verify-opening", "status"))
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--opening-cost-usd")
    parser.add_argument("--proof-reference", default="")
    args = parser.parse_args()
    if args.action == "initialize":
        initialize(args.ledger, args.scope)  # unknown, closed by default
    elif args.action == "verify-opening":
        verify_opening(args.ledger, args.scope, opening_cost_usd=args.opening_cost_usd,
                       proof_reference=args.proof_reference)
    print(json.dumps(status(args.ledger, args.scope)))
