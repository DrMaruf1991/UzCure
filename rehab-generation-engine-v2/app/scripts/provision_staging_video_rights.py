"""Record the owner's STAGING-ONLY delivery rights for the owner-approved registry videos.

Decision and scope: app/features/plan_generation/source_grants/owner_approved_videos.py.

Root. Every owner-approved registry video reached generated plans with no
video (staging, 2026-10-10). Native admission refused each one with
NATIVE_MEDIA_STORAGE_UNAVAILABLE because nothing granted storage, commercial
use or redistribution for the registry videos. This writes exactly the
owner's 2026-10-10 decision: one dataset ``source`` grant, and one byte-bound
``resource`` grant per eligible row. Each row has authority_basis
``owner_decision`` and the manifest digest as evidence, the same shape
migration v1210 records for PubMed/openFDA.

Staging only, enforced here, since the grant tables have no deployment
column:
- refuses a process not declared DEPLOYMENT_CLASS=staging (S1/ENV-1: the
  declared class is the only deployment identity; the ENVIRONMENT label is not);
- refuses any database whose name does not end in ``_staging``;
- is never imported by a migration or by boot. The staging deploy
  (claude-apply-staging-release.sh) is its only caller.

Dry run by default; ``--apply`` writes. Idempotent: ids are deterministic and
existing rows are counted ``unchanged``. Owner rows are written by the table
owner (DATABASE_URL) with FORCE RLS lifted only inside this transaction, as
v1210 does. No session can author an owner decision.

    docker exec -i myrehab-staging-api-1 python -m app.scripts.provision_staging_video_rights [--apply]
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import os
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.features.plan_generation.source_grants import owner_approved_videos as decision

OWNER_TABLES = (
    "source_permission_resources", "source_permission_grants",
    "source_permission_revisions", "source_permission_events",
)


class NotStaging(RuntimeError):
    """This process or database is not the staging deployment the owner granted."""


def staging_refusal(database_name: str, environ: dict | None = None) -> str | None:
    """Why this target is not staging, or None. Production is never granted."""
    env = os.environ if environ is None else environ
    declared = (env.get("DEPLOYMENT_CLASS") or "").strip()
    if declared == "production":
        return "deployment_class_production"
    if declared != "staging":
        return "deployment_class_not_staging"
    if not str(database_name or "").endswith("_staging"):
        return "database_not_staging"
    return None


@dataclass
class Report:
    eligible_rows: int = 0
    created: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)

    def summary(self) -> dict:
        return {"manifest_sha256": decision.manifest_sha256(), "eligible_rows": self.eligible_rows,
                "grants_created": len(self.created), "grants_unchanged": len(self.unchanged)}


class _OwnerWrite:
    """Lift FORCE RLS for the table owner only for this transaction (v1210 pattern)."""

    def __init__(self, db: Session):
        self.db, self.forced = db, []

    def __enter__(self):
        if self.db.get_bind().dialect.name != "postgresql":
            return self
        for table in OWNER_TABLES:
            owner = self.db.execute(sa.text(
                "SELECT c.relowner=r.oid FROM pg_class c CROSS JOIN pg_roles r "
                "WHERE c.oid=to_regclass(:t) AND r.rolname=current_user"), {"t": table}).scalar()
            if not owner:
                raise RuntimeError("The owning database role (DATABASE_URL) is required to record the owner's decision")
        self.db.execute(sa.text("LOCK TABLE " + ", ".join(OWNER_TABLES) + " IN ACCESS EXCLUSIVE MODE"))
        for table in OWNER_TABLES:
            if self.db.execute(sa.text("SELECT relforcerowsecurity FROM pg_class WHERE oid=to_regclass(:t)"),
                               {"t": table}).scalar():
                self.db.execute(sa.text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
                self.forced.append(table)
        return self

    def __exit__(self, *exc):
        if exc[0] is None and self.forced:
            self.db.execute(sa.text("SET CONSTRAINTS ALL IMMEDIATE"))
        for table in self.forced:
            self.db.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
        return False


def _registry_rows(db: Session) -> list[Any]:
    from app.models.exercise_library import ExerciseLibrary

    if db.get_bind().dialect.name == "postgresql":
        db.execute(sa.text("SELECT set_config('app.bypass_rls','on',true)"))
    return db.query(ExerciseLibrary).filter(
        ExerciseLibrary.is_active.is_(True), ExerciseLibrary.video_status == "verified",
    ).all()


def provision(db: Session, *, database_name: str, apply: bool, environ: dict | None = None) -> Report:
    """Record the decision's rows that are missing; the caller's session is committed only with ``apply``."""
    from app.models.source_permission import (
        SourcePermissionEvent, SourcePermissionGrant, SourcePermissionResource, SourcePermissionRevision,
    )

    reason = staging_refusal(database_name, environ)
    if reason is not None:
        raise NotStaging(reason)
    digest = decision.manifest_sha256()
    rows = _registry_rows(db)
    owner_rows = decision.owner_rows(rows)
    report = Report(eligible_rows=len(owner_rows) - 1)
    with _OwnerWrite(db):
        seen: set[str] = set()
        for resource_id, scope, grant in owner_rows:
            if resource_id not in seen and db.get(SourcePermissionResource, resource_id) is None:
                db.add(SourcePermissionResource(
                    id=resource_id, scope_key="public", clinic_id=None, created_by=None,
                    created_at=decision.DECIDED_AT, owner_manifest_sha256=digest,
                    **scope.model_dump(exclude={"context"}),
                ))
                db.flush()
            seen.add(resource_id)
            if db.get(SourcePermissionGrant, grant.grant_id) is not None:
                report.unchanged.append(grant.grant_id)
                continue
            db.add(SourcePermissionGrant(id=grant.grant_id, resource_id=resource_id, scope_key="public",
                                         clinic_id=None, current_revision=grant.revision))
            # Flush in the migration's order (v1210): grant, revision, then event. The
            # unit of work does not order these unrelated mappers; PostgreSQL's
            # events(grant_id, revision) FK refused the event written first (staging
            # deploy 61743d5, 2026-10-10 16:08). The grant->current revision FK is deferred.
            db.flush()
            db.add(SourcePermissionRevision(
                grant_id=grant.grant_id, revision=grant.revision, scope_key="public", clinic_id=None,
                snapshot=grant.model_dump(mode="json", exclude={"authority"}),
                authority_basis=grant.authority.basis, evidence_reference=grant.authority.evidence_reference,
                evidence_sha256=grant.authority.evidence_sha256, reviewed_by=None, recorded_by=None,
                reviewed_at=grant.authority.reviewed_at,
            ))
            db.flush()
            db.add(SourcePermissionEvent(
                id=grant.grant_id, grant_id=grant.grant_id, revision=grant.revision, scope_key="public",
                clinic_id=None, actor_id=None, recorded_at=decision.DECIDED_AT,
                event_kind="owner_decision_issued",
                reason_reference=f"owner decision 2026-10-10 (staging only): {digest}",
            ))
            db.flush()
            report.created.append(grant.grant_id)
    if apply:
        db.commit()
    else:
        db.rollback()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write (default: dry run)")
    args = parser.parse_args(argv)
    from app.db.database import engine

    with Session(bind=engine) as db:
        name = db.execute(sa.text("SELECT current_database()")).scalar() \
            if engine.dialect.name == "postgresql" else ""
        try:
            report = provision(db, database_name=name, apply=args.apply)
        except NotStaging as refused:
            print(json.dumps({"refused": str(refused), "database": name}))
            return 3
    print(json.dumps({"mode": "apply" if args.apply else "dry-run", **report.summary()}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
