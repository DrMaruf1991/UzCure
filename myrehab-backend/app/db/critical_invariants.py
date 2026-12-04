"""The database invariants that decide WHICH row is current, and the check that
proves PostgreSQL is actually enforcing them (Graph 10).

WHY THIS EXISTS. Currency — which plan a patient is on, which episode is open,
which job owns a run — was enforced by Python convention plus one partial
unique index. That index was built with `CREATE UNIQUE INDEX CONCURRENTLY`,
which leaves an INVALID index behind when the build hits a duplicate; the
retry then matched it by name with `IF NOT EXISTS`, skipped creation, and the
migration was marked done. Production ran with the invariant silently NOT
enforced until a repair migration was written (v987's own docstring records
it). An index that exists is not an index that is enforcing anything, and
nothing in the running system ever asked.

So the process now asks, on every probed health check: for each critical
index, does it exist, is it UNIQUE, and is `indisvalid` true. A false here is
a live data-integrity hole, not a warning.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CriticalIndex:
    name: str
    table: str
    invariant: str


CRITICAL_INDEXES: tuple[CriticalIndex, ...] = (
    CriticalIndex(
        name="uq_rehab_plans_one_current_per_patient_clinic",
        table="rehab_plans",
        invariant="one current plan per patient per clinic",
    ),
    CriticalIndex(
        name="uq_generation_episode_sequence",
        table="plan_generation_episodes",
        invariant="one episode per patient per sequence number",
    ),
)

_QUERY = """
SELECT c.relname AS name, i.indisvalid AS valid, i.indisready AS ready, i.indisunique AS uniq
FROM pg_class c
JOIN pg_index i ON i.indexrelid = c.oid
WHERE c.relname = ANY(:names)
"""


def evaluate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure: turn the catalogue rows into the attestation block."""
    found = {str(r["name"]): r for r in rows}
    out = []
    ok = True
    for idx in CRITICAL_INDEXES:
        r = found.get(idx.name)
        entry = {
            "name": idx.name,
            "table": idx.table,
            "invariant": idx.invariant,
            "present": r is not None,
            "unique": bool(r["uniq"]) if r else None,
            "valid": bool(r["valid"]) if r else None,
            "ready": bool(r["ready"]) if r else None,
        }
        entry["enforcing"] = bool(
            entry["present"] and entry["unique"] and entry["valid"] and entry["ready"]
        )
        ok = ok and entry["enforcing"]
        out.append(entry)
    return {"all_enforcing": ok, "indexes": out}


def check(connection: Any) -> dict[str, Any]:
    """Ask PostgreSQL. Any other dialect (the hermetic SQLite suite) reports
    `not_applicable` rather than a false pass."""
    from sqlalchemy import text

    dialect = getattr(getattr(connection, "dialect", None), "name", "")
    if dialect != "postgresql":
        return {"all_enforcing": None, "dialect": dialect or "unknown", "indexes": []}
    result = connection.execute(text(_QUERY), {"names": [i.name for i in CRITICAL_INDEXES]})
    rows = [dict(r._mapping) for r in result]
    block = evaluate(rows)
    block["dialect"] = "postgresql"
    return block
