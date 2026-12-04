"""Record the sha256 of every available registry video, read from our own storage.

The reviewed-media gate binds a registry video only when a recorded review
names the file by its sha256 (app/core/registry_media_authority.py), and no
review can be recorded until that hash is known. This command measures it.
See app/services/registry_video_content.py for where the bytes live.

Staging, on the host, with the deployed API image and the media mounted
read-only (the API container itself does not mount it):

  cd /srv/myrehab
  docker compose --env-file env/staging/stack.env -f infra/compose/app.yml \
    run --rm -T --no-deps \
    -v /srv/myrehab/web/media/exercise-videos:/media/exercise-videos:ro \
    --entrypoint python api \
    -m app.scripts.backfill_video_content_hashes --media-root /media/exercise-videos

That is a dry run: it reads and hashes every file and writes nothing. Add
--apply to record the hashes. Re-running is safe: unchanged files are counted
and left alone, and a replaced file gets its new hash, which retires any
approval recorded for the old bytes.

--http streams the same addresses over HTTPS instead of reading the mount; it
accepts only addresses under VIDEO_BASE_URL and never follows a redirect.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.db.database import SessionLocal
from app.services import registry_video_content as content


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--media-root", help="directory the media base URL is served from (preferred)")
    parser.add_argument("--http", action="store_true", help="stream our own media over HTTPS instead")
    parser.add_argument("--media-base-url", help="defaults to VIDEO_BASE_URL")
    parser.add_argument("--exercise-id", action="append", default=[], help="limit to these exercises (repeatable)")
    parser.add_argument("--limit", type=int, default=None, help="hash at most this many rows")
    parser.add_argument("--apply", action="store_true", help="record the hashes (default: dry run)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if bool(args.media_root) == bool(args.http):
        print("Choose exactly one source: --media-root PATH (preferred) or --http.")
        return 2
    base = (args.media_base_url or content.configured_media_base_url()).strip()
    try:
        content.stored_relative_path(base.rstrip("/") + "/probe/probe.mp4", base)
    except content.MediaLocationError:
        print("The media base must be our https media address (VIDEO_BASE_URL or --media-base-url),")
        print("e.g. https://staging.uzcure.com/media/exercise-videos")
        return 2

    client = None
    if args.media_root:
        root = Path(args.media_root)
        if not root.is_dir():
            print(f"--media-root {root} is not a directory.")
            return 2
        read = content.local_reader(base, root)
        source = f"stored files under {root}"
    else:
        import httpx

        client = httpx.Client(timeout=httpx.Timeout(120.0, connect=10.0), trust_env=False)
        read = content.https_reader(base, client)
        source = f"HTTPS under {base}"

    def progress(done: int, total: int) -> None:
        if done == 1 or done % 100 == 0 or done == total:
            print(f"  {done}/{total}", flush=True)

    print(f"Hashing registry videos from {source} ({'APPLY' if args.apply else 'dry run'}).", flush=True)
    db = SessionLocal()
    try:
        summary = content.backfill_content_hashes(
            db,
            read=read,
            apply=args.apply,
            exercise_ids=args.exercise_id or None,
            limit=args.limit,
            progress=progress,
        )
    finally:
        db.close()
        if client is not None:
            client.close()

    verb = "Recorded" if args.apply else "Would record"
    print(f"Scanned: {summary['scanned']}")
    print(f"{verb} a first hash: {summary['recorded']}")
    print(f"{verb} a changed hash: {summary['changed']} (approvals retired: {summary['reviews_invalidated']})")
    print(f"Unchanged: {summary['unchanged']}")
    print(f"Not under the media base: {summary['not_ours']}  Unreadable: {summary['unreadable']}  "
          f"Changed during the run: {summary['moved_during_run']}")
    if not args.apply:
        print("Dry run: nothing written. Re-run with --apply to record.")
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
