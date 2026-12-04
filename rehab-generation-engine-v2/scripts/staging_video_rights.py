"""Staging deploy entry point for the owner's registry-video delivery rights (STAGING ONLY).

Owner decision 2026-10-10 ("Yes, staging only"; code change approved directly:
"I approve the video grant code change"). The staging deploy is the only caller:

    docker exec -i myrehab-staging-api-1 python scripts/staging_video_rights.py \
        --doctor-user-id <verified staging doctor> --clinic-id <that doctor's clinic> [--apply]

1. app.scripts.provision_staging_video_rights writes the grant rows (refuses any
   production process and any database not named *_staging);
2. app.scripts.register_owner_approved_videos registers one managed object per
   owner-approved verified row (one committed unit of work per row; resumable).
Dry run by default; both steps are idempotent. Exit code is the first non-zero step.
Run it after the API is healthy, never in the boot (ROOT V1-BOOT, app/scripts/library_media.py):
the boot itself records only the rights (library_media --rights).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.scripts import library_media  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--doctor-user-id", type=int, required=True)
    parser.add_argument("--clinic-id", type=int, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    # The two library_media steps (app/scripts/library_media.py): rights, then
    # registration and the invariant reviewed offerable rows == resolvable managed objects.
    rights = library_media.rights(args.apply)
    if rights != 0:
        return rights
    return library_media.register(args.doctor_user_id, args.clinic_id, args.apply)


if __name__ == "__main__":
    raise SystemExit(main())
