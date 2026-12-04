"""Owner approval of registry videos (owner, 2026-10-09: "I approve the 959 videos for staging").

Both directions: a row that passes every check becomes attachable through the
gate generation reads (`registry_media_review`, `to_dict()['has_video']`); a row
that fails any check stays pending and does not.
"""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.registry_media_authority import exercise_content_fingerprint, registry_media_review
from app.models.audit_log import AuditLog
from app.models.exercise_library import ExerciseLibrary
from app.scripts.record_owner_video_approval import main, read_manifest, record_owner_video_approval
from tests.fixture_schema import create_tables

MEDIA = "https://staging.uzcure.com/media/exercise-videos"
DAY = date(2026, 10, 9)


def url(name: str) -> str:
    return f"{MEDIA}/{name}/{name}.mp4"


def make_row(exercise_id, folder, status="pending_review", active=True, link=None):
    return ExerciseLibrary(
        exercise_id=exercise_id, canonical_name=exercise_id.title(), display_name={"en": exercise_id},
        instructions={"en": f"Do {exercise_id}."}, specialty="msk", video_status=status,
        video_url=link or url(folder), is_active=active,
    )


@pytest.fixture
def world(tmp_path):
    root = tmp_path / "exercise-videos"
    for name, data in {"0001_A": b"video-a", "0002_EMPTY": b"", "0004_OTHER": b"video-o",
                       "0005_INACTIVE": b"video-i", "0006_REJ": b"video-r"}.items():
        (root / name).mkdir(parents=True)
        (root / name / f"{name}.mp4").write_bytes(data)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_tables(engine, ExerciseLibrary)
    create_tables(engine, AuditLog)
    Session = sessionmaker(bind=engine, autoflush=False)
    with Session() as db:
        rejected = make_row("EX_REJ", "0006_REJ")
        rejected.video_content_sha256 = hashlib.sha256(b"video-r").hexdigest()
        rejected.video_content_review = {
            "status": "rejected", "reason": "wrong exercise", "reviewed_by": "17",
            "reviewed_at": "2026-10-02T10:00:00Z", "video_url": rejected.video_url,
            "content_sha256": rejected.video_content_sha256,
            "exercise_fingerprint": exercise_content_fingerprint(rejected),
        }
        db.add_all([
            make_row("EX_A", "0001_A"),
            make_row("EX_EMPTY", "0002_EMPTY"),
            make_row("EX_NOFILE", "0003_NOFILE"),
            make_row("EX_URL", "0004_OTHER", link=url("0001_A")),
            make_row("EX_INACTIVE", "0005_INACTIVE", active=False),
            rejected,
        ])
        db.commit()
    manifest = [("EX_A", "0001_A/0001_A.mp4"), ("EX_EMPTY", "0002_EMPTY/0002_EMPTY.mp4"),
                ("EX_NOFILE", "0003_NOFILE/0003_NOFILE.mp4"), ("EX_URL", "0004_OTHER/0004_OTHER.mp4"),
                ("EX_INACTIVE", "0005_INACTIVE/0005_INACTIVE.mp4"), ("EX_REJ", "0006_REJ/0006_REJ.mp4"),
                ("EX_GHOST", "0007_GHOST/0007_GHOST.mp4")]
    yield Session, root, manifest
    engine.dispose()


def run(Session, root, manifest, apply):
    with Session() as db:
        return record_owner_video_approval(db, manifest, media_base_url=MEDIA, media_root=root,
                                           decision_date=DAY, apply=apply)


def state(Session):
    with Session() as db:
        return {r.exercise_id: (registry_media_review(r), r.to_dict()["has_video"], r.video_status,
                                r.video_content_sha256) for r in db.query(ExerciseLibrary)}


def test_dry_run_reports_and_writes_nothing(world):
    Session, root, manifest = world
    before = state(Session)
    report = run(Session, root, manifest, apply=False)
    assert report.counts() == {"approved": 1, "pending": 6}
    assert state(Session) == before
    assert before["EX_A"][0] is None and before["EX_A"][1] is False
    with Session() as db:
        assert db.query(AuditLog).count() == 0


def test_passing_row_becomes_attachable_and_failing_rows_do_not(world):
    Session, root, manifest = world
    report = run(Session, root, manifest, apply=True)
    reasons = {o.exercise_id: o.reason for o in report.outcomes if o.result == "pending"}
    assert reasons == {
        "EX_EMPTY": "file_empty", "EX_NOFILE": "file_missing", "EX_URL": "video_url_differs_from_manifest",
        "EX_INACTIVE": "registry_row_inactive", "EX_REJ": "clinician_rejected", "EX_GHOST": "registry_row_missing",
    }
    after = state(Session)
    review, has_video, status, sha = after["EX_A"]
    assert has_video is True and status == "verified" and sha == hashlib.sha256(b"video-a").hexdigest()
    assert review["authority"] == "owner_decision" and review["reviewed_by"] == "owner"
    assert review["reviewer_role"] == "owner" and review["reviewed_at"] == "2026-10-09T00:00:00Z"
    assert "clinician" not in json.dumps(review)
    for failing in reasons:
        if failing in after:
            assert after[failing][0] is None and after[failing][1] is False
    with Session() as db:
        logs = db.query(AuditLog).all()
        assert [(l.resource_id, l.event_type, l.actor_role) for l in logs] == [
            ("EX_A", "registry.video_review.owner_approval", "owner")]


def test_rerun_is_idempotent(world):
    Session, root, manifest = world
    run(Session, root, manifest, apply=True)
    first = state(Session)
    report = run(Session, root, manifest, apply=True)
    assert report.counts() == {"unchanged": 1, "pending": 6}
    assert state(Session) == first
    with Session() as db:
        assert db.query(AuditLog).count() == 1


def test_changed_bytes_retire_the_approval_and_rerun_names_the_new_file(world):
    Session, root, manifest = world
    run(Session, root, manifest, apply=True)
    (root / "0001_A" / "0001_A.mp4").write_bytes(b"replaced")
    with Session() as db:  # the hash backfill measures the new bytes: approval no longer matches
        r = db.query(ExerciseLibrary).filter_by(exercise_id="EX_A").one()
        r.video_content_sha256 = hashlib.sha256(b"replaced").hexdigest()
        db.commit()
        assert registry_media_review(r) is None
    run(Session, root, manifest, apply=True)
    review = state(Session)["EX_A"][0]
    assert review["content_sha256"] == hashlib.sha256(b"replaced").hexdigest()


def test_the_shipped_manifest_parses_to_959_unique_rows():
    rows = read_manifest("data/registry-import/exercise_video_manifest.csv")
    assert len(rows) == 959 == len({r[0] for r in rows})


def test_cli_refuses_without_media_root(tmp_path, capsys):
    assert main(["--manifest", "data/registry-import/exercise_video_manifest.csv", "--media-root",
                 str(tmp_path / "nope"), "--media-base-url", MEDIA, "--decision-date", "2026-10-09"]) == 2
