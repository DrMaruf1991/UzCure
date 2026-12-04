"""The library-video steps: rights at boot (staging only), registration as its own resumable command.

ROOT V1. The 959 owner-reviewed videos were never registered because their
provisioning was a manual per-environment script nobody ran (61743d5), and its
first run on staging rolled back on a flush-order fault (b99c785). The deploy
measures the invariant ``reviewed offerable rows == resolvable managed
objects`` (infrastructure/library_media.library_media_readiness).

ROOT V1-BOOT (staging, a9d9869 attempt 2, 2026-10-11). The boot ran rights AND
registration (``--apply``) synchronously inside the bootstrap lock, before the
server started: 959 files at a measured ~8.3 s each (66 in 9 minutes, ~2.2 h in
all); the API never became healthy and the deploy rolled back. Copying files is
optional media work and never stops the boot (owner media rule 2). So the steps
are split by what the boot may wait for:

    python -m app.scripts.library_media --check [--strict] [--doctor-user-id <id> --clinic-id <id>]
        read-only: print the invariant; with --strict exit 3 unless it is CONSISTENT.
        Objects are read as the verified clinic catalogue principal (the explicit pair,
        else LIBRARY_MEDIA_ACTOR=<doctor user id>:<clinic id>): managed_media_objects
        admits no bypass read (ROOT V5). Without a principal the state is UNMEASURED.
    python -m app.scripts.library_media --verify [--strict] [--doctor-user-id <id> --clinic-id <id>]
        read-only identity audit (infrastructure/library_media.library_media_verification):
        reviewed_offerable, resolvable, duplicate assets and permission-bound public
        registrations (expect 0), distinct contents and shared-content groups,
        approved associations without an object, objects without an association; with
        --strict exits 3 for unresolved objects, missing current approvals,
        duplicate identities, invalid metadata or unreachable associations/objects.
        Distinct content and shared-content counts are informational.
    python -m app.scripts.library_media --rights [--apply]
        THE BOOT STEP. The owner's STAGING-ONLY video rights
        (provision_staging_video_rights: fast, idempotent database rows); any
        other database or a production process is refused and skipped, so
        production is never granted anything. Then the invariant, printed.
        No file is read or copied.
    python -m app.scripts.library_media --register --doctor-user-id <id> --clinic-id <id> [--apply]
        AFTER the API is healthy (a deploy step or an operator, while the API
        serves). One unit of work per eligible reviewed row
        (register_owner_approved_videos -> library_media.record_library_video),
        each committed alone and idempotent, so an interrupted run resumes where
        it stopped (registered rows are ``unchanged``). Holds no bootstrap lock.
        Progress is the readiness payload's ``resolvable`` count. Then the
        invariant, printed; with --apply exit 0 only when it holds.
Without --apply every writing step is a dry run.

Registration is idempotent by content: a row that already resolves its object is
``unchanged``; a managed object already holding exactly the row's record and bytes
is linked (``reused``, audited as a relink) and never copied again; the V4 asset
and association rows are upserted by content sha256 and kept. Files a rolled-back
run left on disk WITHOUT a database row (staging: the 66 copies moved aside to
objects.orphan-a9d9869-attempt2-20261011) are neither adopted nor deleted: a
descriptor comes only from a managed_media_objects row or from a fresh verified
copy (NativeMediaStore.stage_local), and the store reads only
``<object root>/objects/<id>/<sha256>.bin`` named by such a descriptor.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json


def _principal(doctor_user_id: int | None, clinic_id: int | None) -> tuple[int, int] | None:
    """An explicit --doctor-user-id/--clinic-id pair, else the deployment's LIBRARY_MEDIA_ACTOR."""
    from app.features.plan_generation.infrastructure.library_media import configured_principal

    if doctor_user_id is not None and clinic_id is not None:
        return doctor_user_id, clinic_id
    return configured_principal()


@contextmanager
def _bound(principal: tuple[int, int] | None):
    """Bind the catalogue principal for this operator command (ROOT V5). The plan-generation
    package itself binds a tenant only in the worker and the presentation refresh."""
    from app.db.rls_session import reset_current_clinic, reset_current_user, set_current_clinic, set_current_user

    if principal is None:
        yield
        return
    user, clinic = set_current_user(principal[0]), set_current_clinic(principal[1])
    try:
        yield
    finally:
        reset_current_clinic(clinic)
        reset_current_user(user)


def check(strict: bool, principal: tuple[int, int] | None = None) -> int:
    principal = principal or _principal(None, None)
    from sqlalchemy import text

    from app.db.database import SessionLocal
    from app.features.plan_generation.infrastructure.library_media import CONSISTENT, library_media_readiness

    with _bound(principal), SessionLocal() as db:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SET TRANSACTION READ ONLY"))
            db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
        result = library_media_readiness(db, principal=principal)
        db.rollback()
    print(json.dumps({"library_media": result}, sort_keys=True))
    return 3 if strict and result["state"] != CONSISTENT else 0


def verify(strict: bool, principal: tuple[int, int] | None = None) -> int:
    principal = principal or _principal(None, None)
    from sqlalchemy import text

    from app.db.database import SessionLocal
    from app.features.plan_generation.infrastructure.library_media import library_media_verification

    with _bound(principal), SessionLocal() as db:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SET TRANSACTION READ ONLY"))
            db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
        result = library_media_verification(db, principal=principal)
        db.rollback()
    print(json.dumps({"library_media_verification": result}, sort_keys=True))
    clean = all(result[k] == 0 for k in (
        "unresolvable", "without_approved_association", "duplicate_assets", "duplicate_public_objects", "invalid_public_objects",
        "associations_without_object", "objects_without_association"))
    return 3 if strict and not clean else 0


def rights(apply: bool) -> int:
    """The boot step: staging-only rights rows, then the (non-strict) readiness read."""
    from app.scripts import provision_staging_video_rights

    code = provision_staging_video_rights.main(["--apply"] if apply else [])
    if code not in (0, 3):  # 3 = not staging: nothing granted, nothing written
        return code
    return check(strict=False)


def register(doctor_user_id: int, clinic_id: int, apply: bool) -> int:
    """The registration command: one committed unit of work per row, then the invariant."""
    from app.scripts import register_owner_approved_videos

    register_owner_approved_videos.main(
        ["--doctor-user-id", str(doctor_user_id), "--clinic-id", str(clinic_id), *(["--apply"] if apply else [])]
    )
    return check(strict=apply, principal=(doctor_user_id, clinic_id))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--rights", action="store_true")
    mode.add_argument("--register", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--doctor-user-id", type=int)
    parser.add_argument("--clinic-id", type=int)
    args = parser.parse_args(argv)
    if args.check:
        return check(args.strict) if args.doctor_user_id is None else check(
            args.strict, _principal(args.doctor_user_id, args.clinic_id))
    if args.verify:
        return verify(args.strict) if args.doctor_user_id is None else verify(
            args.strict, _principal(args.doctor_user_id, args.clinic_id))
    if args.rights:
        return rights(args.apply)
    if args.doctor_user_id is None or args.clinic_id is None:
        parser.error("--register needs --doctor-user-id and --clinic-id")
    return register(args.doctor_user_id, args.clinic_id, args.apply)


if __name__ == "__main__":
    raise SystemExit(main())
