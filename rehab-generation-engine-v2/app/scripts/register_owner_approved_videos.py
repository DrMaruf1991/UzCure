"""Register one managed native object per owner-approved registry video (catalogue registration).

Root. A reviewed registry video reaches a plan only as a server-managed object
(native_plan_media). The only writer linking a registry row to such an object
was the per-exercise Doctor route (host registry_video_review). For the 959
owner-approved videos nothing had registered any object: 0 managed_media_objects
on staging, so admission answered NATIVE_MEDIA_STORAGE_UNAVAILABLE for every
one of them.

This runs the SAME unit of work as that route, row by row:
admit_catalogue_registration -> stage_catalogue_object ->
register_catalogue_object. Rights are re-admitted under the dataset lock, and
the object records the actual Doctor actor. Every registration writes one
audit_logs row in the same transaction. It never creates a grant: without the
owner's video rights (provision_staging_video_rights) each row is refused
``source_authority_unavailable`` and nothing is written.

Eligible rows are exactly owner_approved_videos.eligible (active, verified,
with a current owner_decision content approval). The registered object is
PUBLIC (the owner's grant is public scope), so one run serves every clinic.

Dry run by default (admission only, then rollback); ``--apply`` registers.
Idempotent: a row whose clinic already resolves an object is ``unchanged``.

    docker exec -i myrehab-staging-api-1 python -m app.scripts.register_owner_approved_videos \
        --doctor-user-id <verified doctor> --clinic-id <active membership clinic> [--apply]
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
import json
from pathlib import PurePosixPath
from typing import Any, Callable
from urllib.parse import unquote, urlsplit

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.features.plan_generation.source_grants import owner_approved_videos as decision


def relative_media_path(video_url: str, media_base_url: str) -> str | None:
    """The file below the media root that ``video_url`` names, or None (never outside it)."""
    try:
        base, target = urlsplit(media_base_url.strip()), urlsplit((video_url or "").strip())
    except ValueError:
        return None
    if (base.scheme != "https" or target.scheme != "https" or not base.hostname
            or (target.hostname or "").lower() != base.hostname.lower() or target.port != base.port
            or target.query or target.fragment or target.username or target.password):
        return None
    prefix = base.path.rstrip("/") + "/"
    if not target.path.startswith(prefix):
        return None
    relative = unquote(target.path[len(prefix):])
    parts = PurePosixPath(relative).parts
    if not parts or "\\" in relative or any(p in ("", ".", "..") for p in parts) or relative.startswith("/"):
        return None
    return relative


@dataclass
class Outcome:
    exercise_id: str
    result: str  # registered | reused | would_register | unchanged | refused
    reason: str | None = None


@dataclass
class Report:
    outcomes: list[Outcome] = field(default_factory=list)

    def counts(self) -> dict:
        return dict(Counter(o.result for o in self.outcomes))

    def reasons(self) -> dict:
        return dict(Counter(o.reason for o in self.outcomes if o.result == "refused"))


def _eligible_rows(db: Session) -> list[Any]:
    from app.models.exercise_library import ExerciseLibrary

    rows = db.query(ExerciseLibrary).filter(
        ExerciseLibrary.is_active.is_(True), ExerciseLibrary.video_status == "verified",
    ).order_by(ExerciseLibrary.exercise_id).all()
    return [row for row in rows if decision.eligible(row)]


def register_owner_approved_videos(
    db: Session, *, store: Any, clinic_id: int, actor_id: int, media_base_url: str, apply: bool,
    audit: Callable[..., Any] | None = None,
) -> Report:
    """Admit (and with ``apply`` stage and register) every eligible row. The caller sets the actor/clinic context.

    Each row is ONE unit of work (infrastructure/library_media.record_library_video):
    rights re-admitted for its exact bytes, object registered, audit row written,
    committed together or not at all.
    """
    from app.features.plan_generation.infrastructure.library_media import record_library_video
    from app.models.exercise_library import ExerciseLibrary

    report = Report()
    exercise_ids = [row.exercise_id for row in _eligible_rows(db)]
    db.commit()
    for exercise_id in exercise_ids:
        row = db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id == exercise_id).one_or_none()
        if row is None or not decision.eligible(row):
            db.rollback()
            report.outcomes.append(Outcome(exercise_id, "refused", "no_longer_eligible"))
            continue
        done = record_library_video(
            db, row=row, store=store, clinic_id=clinic_id, actor_id=actor_id,
            relative_path=relative_media_path(row.video_url, media_base_url), apply=apply,
            authority_manifest_sha256=decision.manifest_sha256(),
        )
        report.outcomes.append(Outcome(done.exercise_id, done.result, done.reason))
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--doctor-user-id", type=int, required=True)
    parser.add_argument("--clinic-id", type=int, required=True)
    parser.add_argument("--apply", action="store_true", help="register (default: dry run, admission only)")
    args = parser.parse_args(argv)
    from app.core.config import get_settings
    from app.core.managed_media_storage import MediaStorageError, NativeMediaStore
    from app.db.database import SessionLocal
    from app.db.rls_session import reset_current_clinic, reset_current_user, set_current_clinic, set_current_user

    settings = get_settings()
    base = str(getattr(settings, "VIDEO_BASE_URL", "") or "").strip()
    store = None
    if settings.NATIVE_MEDIA_SOURCE_ROOT and settings.NATIVE_MEDIA_OBJECT_ROOT:
        try:
            store = NativeMediaStore(settings.NATIVE_MEDIA_SOURCE_ROOT, settings.NATIVE_MEDIA_OBJECT_ROOT)
        except MediaStorageError as exc:
            print(json.dumps({"refused": "native_store_unavailable", "detail": str(exc)}))
            return 2
    if not base or (args.apply and store is None):
        print(json.dumps({"refused": "need VIDEO_BASE_URL and, for --apply, NATIVE_MEDIA_SOURCE_ROOT/OBJECT_ROOT"}))
        return 2
    user, clinic = set_current_user(args.doctor_user_id), set_current_clinic(args.clinic_id)
    db = SessionLocal()
    try:
        report = register_owner_approved_videos(
            db, store=store, clinic_id=args.clinic_id, actor_id=args.doctor_user_id,
            media_base_url=base, apply=args.apply,
        )
    finally:
        db.close()
        reset_current_clinic(clinic)
        reset_current_user(user)
    print(json.dumps({"mode": "apply" if args.apply else "dry-run", "counts": report.counts(),
                      "refused_reasons": report.reasons()}, sort_keys=True))
    return 0 if not report.reasons() else 1


if __name__ == "__main__":
    raise SystemExit(main())
