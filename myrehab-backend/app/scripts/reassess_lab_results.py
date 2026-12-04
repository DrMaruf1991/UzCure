"""Re-assess stored lab results through the one interpretation owner (app.domain.lab_result_assessment).

WHY. Before 274f8927, patient_labs.create_lab_result classified from a unit-blind table: glucose 5.5
mmol/L [3.9-6.1] -> CRITICAL_LOW, creatinine 88 umol/L [62-106] -> CRITICAL_HIGH. On PostgreSQL those
two values (12/13 chars) never fit abnormal_direction VARCHAR(10) (v709), so such an insert raised
StringDataRightTruncation and nothing was stored (ISOLATED-PG, 2026-10-08). What DID persist wrongly is
"not abnormal" for a result with no usable range or unit, and LOW/HIGH from an inverted range. Every reader
uses the stored flag, including the generation context snapshot (patient_context_snapshot.py _lab_data,
which renders "abnormal: no"), so those rows keep feeding a "normal" claim after the code fix.

WHAT IT CHANGES. Only `is_abnormal` and `abnormal_direction`, recomputed from each row's own value,
unit and reference range. It never changes `released_at`, `reviewed_*`, values, units or ranges: a row
that was held stays held for a clinician, and a row a patient could already read stays readable.

MODES (default is --dry-run; nothing is written without --apply):
  --dry-run              counts only: rows scanned, unchanged, and each before->after transition.
  --apply --journal F    writes every planned change to F (JSON lines: id, before, after) BEFORE the
                         single transaction that applies them; refuses if F exists.
  --revert --journal F   restores `before` for each journalled row whose current values still equal
                         `after` (a row edited since is left alone and counted).
Idempotent: a second --apply plans 0 changes. Output carries counts and row ids only, never PHI.

Run against production or staging only with the owner's explicit authorization.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.domain.lab_result_assessment import assess_lab_result
from app.models.patient_lab_result import PatientLabResult

FIELDS = ("is_abnormal", "abnormal_direction")


def _state(is_abnormal, direction) -> dict:
    return {"is_abnormal": is_abnormal, "abnormal_direction": direction}


def _label(state: dict) -> str:
    flag = {True: "abnormal", False: "normal", None: "unassessed"}[state["is_abnormal"]]
    return f"{flag}/{state['abnormal_direction'] or '-'}"


def plan_changes(db: Session) -> tuple[int, list[dict]]:
    rows = db.execute(
        select(PatientLabResult.id, PatientLabResult.value, PatientLabResult.unit, PatientLabResult.reference_min,
               PatientLabResult.reference_max, PatientLabResult.is_abnormal, PatientLabResult.abnormal_direction)
        .order_by(PatientLabResult.id)
    ).all()
    changes = []
    for row in rows:
        assessment = assess_lab_result(row.value, row.unit, row.reference_min, row.reference_max)
        before = _state(row.is_abnormal, row.abnormal_direction)
        after = _state(assessment.is_abnormal, assessment.direction)
        if before != after:
            changes.append({"id": row.id, "before": before, "after": after})
    return len(rows), changes


def summary(scanned: int, changes: list[dict]) -> dict:
    transitions = Counter(f"{_label(c['before'])} -> {_label(c['after'])}" for c in changes)
    return {"scanned": scanned, "unchanged": scanned - len(changes), "to_change": len(changes),
            "transitions": dict(sorted(transitions.items()))}


def apply(db: Session, journal: Path) -> dict:
    if journal.exists():
        raise SystemExit(f"refusing: journal {journal} exists")
    scanned, changes = plan_changes(db)
    with journal.open("x", encoding="utf-8") as stream:
        for change in changes:
            stream.write(json.dumps(change) + "\n")
    for change in changes:
        db.execute(update(PatientLabResult).where(PatientLabResult.id == change["id"]).values(**change["after"]))
    db.commit()
    return summary(scanned, changes)


def revert(db: Session, journal: Path) -> dict:
    restored = skipped = 0
    for line in journal.read_text(encoding="utf-8").splitlines():
        change = json.loads(line)
        current = db.execute(select(PatientLabResult.is_abnormal, PatientLabResult.abnormal_direction)
                             .where(PatientLabResult.id == change["id"])).first()
        if current is None or _state(*current) != change["after"]:
            skipped += 1
            continue
        db.execute(update(PatientLabResult).where(PatientLabResult.id == change["id"]).values(**change["before"]))
        restored += 1
    db.commit()
    return {"restored": restored, "skipped_changed_since": skipped}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True)
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--revert", action="store_true")
    parser.add_argument("--journal", type=Path)
    args = parser.parse_args(argv)
    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        if args.apply or args.revert:
            if args.journal is None:
                parser.error("--apply/--revert need --journal")
            result = apply(db, args.journal) if args.apply else revert(db, args.journal)
        else:
            result = summary(*plan_changes(db))
        print(json.dumps(result, sort_keys=True))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
