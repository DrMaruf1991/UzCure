#!/usr/bin/env python3
"""The post-job watchdog's operator commands (owner directive 2026-10-16 §3, §5, §8).

Run inside the API container (the image carries scripts/):

    python scripts/watchdog.py reconcile [--since 24h|2026-10-16T00:00:00Z] [--limit 25]
    python scripts/watchdog.py reconcile --job <id> [--force]
    python scripts/watchdog.py report [--since 24h] [--limit 200] [--json]

`reconcile` audits terminal generation jobs the event-driven watchdog missed:
bounded (at most --limit jobs, newest first, that finished since --since and
carry no watchdog_audit event after their completion); `--job` audits one job,
`--force` audits it again even when a verdict exists (a re-audit after a watchdog
change). One line per job: job id, status, outcome, release, counts, issue keys,
gaps, source. No clinical text.

`report` reads the recorded verdicts (never re-audits, never calls a provider)
and prints Markdown: one row per audited job, then the deduplicated issues
(issue key → affected jobs, owner file, hypothesis). `--json` prints the same
as JSON for a receipts directory.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def parse_since(value: str) -> datetime:
    match = re.fullmatch(r"(\d+)([hdm])", value.strip())
    if match:
        amount, unit = int(match.group(1)), match.group(2)
        delta = {"h": timedelta(hours=amount), "d": timedelta(days=amount), "m": timedelta(minutes=amount)}[unit]
        return datetime.now(timezone.utc) - delta
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _line(job_id: str, report: dict | None) -> str:
    if report is None:
        return f"{job_id} not_terminal_or_missing"
    return (f"{job_id} status={report.get('status')} outcome={report.get('outcome')} release={report.get('release')} "
            f"blocking={report.get('blocking')} attention={report.get('attention')} issue_keys={','.join(report.get('issue_keys') or [])} "
            f"gaps={','.join(report.get('gaps') or [])} engine_commit={report.get('engine_commit')} source={report.get('source')}")


def reconcile(args: argparse.Namespace) -> int:
    from app.db.database import SessionLocal
    from app.features.plan_generation.infrastructure.watchdog_audit import audit_job, unaudited_terminal_jobs

    db = SessionLocal()
    try:
        if args.job:
            print(_line(args.job, audit_job(db, args.job, force=args.force, source="reconcile")))
            return 0
        pending = unaudited_terminal_jobs(db, since=parse_since(args.since), limit=args.limit)
        print(f"unaudited terminal jobs since {args.since}: {len(pending)}")
        for job_id in pending:
            try:
                print(_line(job_id, audit_job(db, job_id, source="reconcile")))
            except Exception as exc:  # noqa: BLE001 - one bad row must not stop the rest
                db.rollback()
                print(f"{job_id} audit_failed {type(exc).__name__}")
        return 0
    finally:
        db.close()


def collect(db, *, since: datetime, limit: int) -> dict:
    from app.features.plan_generation.application.watchdog import EVENT_TYPE
    from app.models.plan_generation_event import PlanGenerationEvent

    rows = (db.query(PlanGenerationEvent.job_id, PlanGenerationEvent.at, PlanGenerationEvent.meta)
            .filter(PlanGenerationEvent.event_type == EVENT_TYPE, PlanGenerationEvent.at >= since)
            .order_by(PlanGenerationEvent.at.desc()).limit(limit * 4).all())
    latest: dict[str, dict] = {}
    for job_id, at, meta in rows:
        if job_id not in latest and isinstance(meta, dict):
            latest[job_id] = {"job_id": job_id, "at": at.isoformat() if at else None, **meta}
        if len(latest) >= limit:
            break
    issues: dict[str, dict] = defaultdict(lambda: {"jobs": [], "severity": "", "owner": "", "hypothesis": "", "check": ""})
    for job_id, report in latest.items():
        for verdict in report.get("verdicts") or []:
            issue = issues[str(verdict.get("issue_key"))]
            if job_id not in issue["jobs"]:
                issue["jobs"].append(job_id)
            issue.update(severity=verdict.get("severity"), owner=verdict.get("owner"), hypothesis=verdict.get("hypothesis"), check=verdict.get("check"))
    return {"jobs": list(latest.values()), "issues": {k: v for k, v in sorted(issues.items())}}


def markdown(data: dict) -> str:
    lines = ["# Watchdog report", "", "| job | status | outcome | release | blocking | attention | issue keys | gaps | engine commit | source |", "|---|---|---|---|---|---|---|---|---|---|"]
    for r in data["jobs"]:
        lines.append(f"| {r['job_id']} | {r.get('status')} | {r.get('outcome')} | {r.get('release')} | {r.get('blocking')} | {r.get('attention')} | "
                     f"{', '.join(r.get('issue_keys') or [])} | {', '.join(r.get('gaps') or [])} | {str(r.get('engine_commit') or '')[:12]} | {r.get('source')} |")
    lines += ["", "## Issues (deduplicated by issue key)", "", "| issue key | severity | jobs | owner | hypothesis |", "|---|---|---|---|---|"]
    for key, issue in data["issues"].items():
        lines.append(f"| {key} | {issue['severity']} | {len(issue['jobs'])} ({', '.join(issue['jobs'][:5])}) | {issue['owner']} | {issue['hypothesis']} |")
    blocked = sum(1 for r in data["jobs"] if r.get("release") == "BLOCK")
    lines += ["", f"Jobs audited: {len(data['jobs'])}; release BLOCK: {blocked}; issues: {len(data['issues'])}."]
    return "\n".join(lines) + "\n"


def report(args: argparse.Namespace) -> int:
    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        data = collect(db, since=parse_since(args.since), limit=args.limit)
    finally:
        db.close()
    print(json.dumps(data, indent=2, sort_keys=True, default=str) if args.json else markdown(data))
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rec = sub.add_parser("reconcile")
    rec.add_argument("--since", default="24h")
    rec.add_argument("--limit", type=int, default=25)
    rec.add_argument("--job")
    rec.add_argument("--force", action="store_true")
    rec.set_defaults(run=reconcile)
    rep = sub.add_parser("report")
    rep.add_argument("--since", default="24h")
    rep.add_argument("--limit", type=int, default=200)
    rep.add_argument("--json", action="store_true")
    rep.set_defaults(run=report)
    args = parser.parse_args(argv)
    return int(args.run(args))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
