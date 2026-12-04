"""The sha256 of every registry video we serve, read from our own storage.

The reviewed-media gate names a video by the sha256 of its bytes, and nothing
ever produced that hash: `video_content_sha256` was NULL on all 2,461 staging
rows on 2026-10-01, so no review could be recorded. These tests run the
backfill over fixture files on a real (in-memory) database.
"""

from __future__ import annotations

import hashlib
import json

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.registry_media_authority import (
    exercise_content_fingerprint,
    registry_media_candidate_url,
    registry_media_review,
)
from app.models.audit_log import AuditLog
from app.models.exercise_library import ExerciseLibrary
from app.services import registry_video_content as content
from app.services.registry_video_content import (
    MediaLocationError,
    MediaReadError,
    backfill_content_hashes,
    https_reader,
    local_reader,
    sha256_of_stream,
    stored_file,
    stored_relative_path,
)
from tests.fixture_schema import create_tables


MEDIA = "https://staging.uzcure.com/media/exercise-videos"


def url_for(name: str) -> str:
    return f"{MEDIA}/{name}/{name}.mp4"


@pytest.fixture
def storage(tmp_path):
    root = tmp_path / "exercise-videos"
    files = {
        "0001_A": b"\x00\x00\x00\x18ftypmp42 first video bytes",
        "0002_B": b"\x00\x00\x00\x18ftypmp42 second video, a little longer",
        "0003_C": b"\x00\x00\x00\x18ftypmp42 third",
    }
    for name, data in files.items():
        (root / name).mkdir(parents=True)
        (root / name / f"{name}.mp4").write_bytes(data)
    return root, files


@pytest.fixture
def db_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_tables(engine, ExerciseLibrary)
    create_tables(engine, AuditLog)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with Session() as db:
        db.add_all(
            [
                row("EX_A", "verified", url_for("0001_A")),
                row("EX_B", "pending_review", url_for("0002_B")),
                row("EX_C", "verified", url_for("0003_C")),
                row("EX_MISSING", "verified", url_for("0009_MISSING")),
                row("EX_ELSEWHERE", "verified", "https://cdn.example.org/exercise-videos/0001_A/0001_A.mp4"),
                row("EX_DEAD", "unavailable", "https://myrehabvideos.blob.core.windows.net/exercise-videos/X/X.mp4"),
                row("EX_PLACEHOLDER", "placeholder", None),
            ]
        )
        db.commit()
    yield Session
    engine.dispose()


def row(exercise_id, status, url):
    return ExerciseLibrary(
        exercise_id=exercise_id,
        canonical_name=exercise_id.title(),
        display_name={"en": exercise_id.title()},
        instructions={"en": f"Do {exercise_id} slowly."},
        specialty="msk",
        video_status=status,
        video_url=url,
        is_active=True,
    )


def snapshot(Session):
    with Session() as db:
        return {
            r.exercise_id: (r.video_status, r.video_url, r.video_content_sha256, r.video_content_review)
            for r in db.query(ExerciseLibrary)
        }


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ── where a video lives ──────────────────────────────────────────────────────


def test_only_our_media_address_maps_into_the_media_root(tmp_path):
    assert stored_relative_path(url_for("0001_A"), MEDIA) == "0001_A/0001_A.mp4"
    assert stored_relative_path(url_for("0001_A"), MEDIA + "/") == "0001_A/0001_A.mp4"
    assert stored_relative_path(f"{MEDIA}/a%20b/c.mp4", MEDIA) == "a b/c.mp4"
    assert stored_file(url_for("0001_A"), media_base_url=MEDIA, media_root=tmp_path) == (
        tmp_path / "0001_A" / "0001_A.mp4"
    ).resolve()
    for foreign in (
        "https://cdn.example.org/media/exercise-videos/0001_A/0001_A.mp4",
        "http://staging.uzcure.com/media/exercise-videos/0001_A/0001_A.mp4",
        "https://staging.uzcure.com:8443/media/exercise-videos/0001_A/0001_A.mp4",
        "https://user:pw@staging.uzcure.com/media/exercise-videos/0001_A/0001_A.mp4",  # pragma: allowlist secret -- reject URL userinfo fixture
        "https://staging.uzcure.com/media/other/0001_A.mp4",
        "https://staging.uzcure.com/media/exercise-videos-evil/0001_A.mp4",
        f"{MEDIA}/0001_A/0001_A.mp4?sig=1",
        f"{MEDIA}/0001_A/0001_A.mp4#t=1",
        f"{MEDIA}/../secrets/key.mp4",
        f"{MEDIA}/0001_A/%2e%2e/%2e%2e/etc/passwd",
        f"{MEDIA}/0001_A%2F..%2F..%2Fpasswd",
        f"{MEDIA}/0001_A\\..\\passwd",
        f"{MEDIA}/",
        f"{MEDIA}",
        "",
    ):
        with pytest.raises(MediaLocationError):
            stored_relative_path(foreign, MEDIA)


def test_the_hash_is_streamed_in_bounded_chunks():
    data = bytes(range(256)) * 3 + b"tail"

    class Spy:
        def __init__(self):
            self.offset, self.requests = 0, []

        def read(self, size=-1):
            self.requests.append(size)
            chunk = data[self.offset : self.offset + size]
            self.offset += len(chunk)
            return chunk

    spy = Spy()
    assert sha256_of_stream(spy, chunk_bytes=7) == (digest(data), len(data))
    assert spy.requests and set(spy.requests) == {7}


# ── the backfill ─────────────────────────────────────────────────────────────


def test_a_dry_run_reports_every_outcome_and_writes_nothing(db_factory, storage):
    root, files = storage
    before = snapshot(db_factory)
    with db_factory() as db:
        summary = backfill_content_hashes(db, read=local_reader(MEDIA, root), apply=False)
    assert summary == {
        "applied": False,
        "scanned": 5,
        "recorded": 2 + 1,
        "changed": 0,
        "unchanged": 0,
        "reviews_invalidated": 0,
        "not_ours": 1,
        "unreadable": 1,
        "moved_during_run": 0,
        "bytes_read": sum(len(v) for v in files.values()),
    }
    assert snapshot(db_factory) == before


def test_apply_records_each_hash_once_and_a_rerun_changes_nothing(db_factory, storage):
    root, files = storage
    with db_factory() as db:
        first = backfill_content_hashes(db, read=local_reader(MEDIA, root), apply=True)
    stored = snapshot(db_factory)
    assert first["recorded"] == 3 and first["applied"] is True
    assert stored["EX_A"][2] == digest(files["0001_A"])
    assert stored["EX_B"][2] == digest(files["0002_B"])
    assert stored["EX_C"][2] == digest(files["0003_C"])
    for untouched in ("EX_MISSING", "EX_ELSEWHERE", "EX_DEAD", "EX_PLACEHOLDER"):
        assert stored[untouched][2] is None
    # The backfill measures; it never reviews and never changes availability.
    assert {k: v[0] for k, v in stored.items()} == {
        "EX_A": "verified", "EX_B": "pending_review", "EX_C": "verified", "EX_MISSING": "verified",
        "EX_ELSEWHERE": "verified", "EX_DEAD": "unavailable", "EX_PLACEHOLDER": "placeholder",
    }
    assert all(v[3] is None for v in stored.values())

    with db_factory() as db:
        again = backfill_content_hashes(db, read=local_reader(MEDIA, root), apply=True)
    assert (again["recorded"], again["changed"], again["unchanged"]) == (0, 0, 3)
    assert snapshot(db_factory) == stored


def test_a_replaced_file_invalidates_the_approval_recorded_for_the_old_bytes(db_factory, storage):
    root, files = storage
    with db_factory() as db:
        backfill_content_hashes(db, read=local_reader(MEDIA, root), apply=True)
        approved = db.query(ExerciseLibrary).filter_by(exercise_id="EX_A").one()
        approved.video_content_review = {
            "status": "approved",
            "reviewed_by": "41",
            "reviewed_at": "2026-10-01T10:00:00Z",
            "video_url": approved.video_url,
            "content_sha256": approved.video_content_sha256,
            "exercise_fingerprint": exercise_content_fingerprint(approved),
        }
        db.commit()
        assert registry_media_review(approved) is not None
        recorded = dict(approved.video_content_review)

    replaced = b"\x00\x00\x00\x18ftypmp42 a different demonstration"
    (root / "0001_A" / "0001_A.mp4").write_bytes(replaced)
    with db_factory() as db:
        summary = backfill_content_hashes(db, read=local_reader(MEDIA, root), apply=True)
    assert (summary["changed"], summary["reviews_invalidated"], summary["unchanged"]) == (1, 1, 2)

    with db_factory() as db:
        value = db.query(ExerciseLibrary).filter_by(exercise_id="EX_A").one()
        assert value.video_content_sha256 == digest(replaced)
        assert value.video_content_review == recorded  # the record stands; it names the old bytes
        assert value.video_status == "verified"
        assert registry_media_review(value) is None
        assert registry_media_candidate_url(value) == value.video_url
        events = [(a.event_type, a.resource_id, json.loads(a.detail)) for a in db.query(AuditLog).order_by(AuditLog.id)]
    changed = [e for e in events if e[0] == "registry.video_hash.changed"]
    assert [(e[1], e[2]["before"], e[2]["after"], e[2]["approval_invalidated"]) for e in changed] == [
        ("EX_A", digest(files["0001_A"]), digest(replaced), True)
    ]
    runs = [e for e in events if e[0] == "registry.video_hash.backfill"]
    assert len(runs) == 2 and runs[-1][2]["changed"] == 1


def test_a_row_relinked_while_its_file_is_read_is_not_overwritten(db_factory, storage):
    root, _ = storage
    read = local_reader(MEDIA, root)

    def relinking_read(url):
        result = read(url)
        if url.endswith("0001_A.mp4"):
            with db_factory() as other:
                moved = other.query(ExerciseLibrary).filter_by(exercise_id="EX_A").one()
                moved.video_url = url_for("0003_C")
                other.commit()
        return result

    with db_factory() as db:
        summary = backfill_content_hashes(db, read=relinking_read, apply=True)
    assert summary["moved_during_run"] == 1
    assert snapshot(db_factory)["EX_A"][2] is None


def test_selected_exercises_and_a_limit_bound_the_run(db_factory, storage):
    root, _ = storage
    with db_factory() as db:
        assert backfill_content_hashes(
            db, read=local_reader(MEDIA, root), apply=True, exercise_ids=["EX_C"]
        )["scanned"] == 1
        assert backfill_content_hashes(db, read=local_reader(MEDIA, root), apply=False, limit=2)["scanned"] == 2
    stored = snapshot(db_factory)
    assert stored["EX_C"][2] is not None and stored["EX_A"][2] is None


# ── reading over HTTPS (opt-in) ──────────────────────────────────────────────


def test_https_reading_is_restricted_to_our_media_address_and_streams():
    data = b"\x00\x00\x00\x18ftypmp42 streamed over https" * 50
    seen = []

    def handler(request):
        seen.append(str(request.url))
        path = request.url.path
        if path.endswith("/ok/ok.mp4"):
            return httpx.Response(200, headers={"content-type": "video/mp4"}, content=data)
        if path.endswith("/html/html.mp4"):
            return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>")
        if path.endswith("/moved/moved.mp4"):
            return httpx.Response(302, headers={"location": "https://elsewhere.example/x.mp4"})
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        read = https_reader(MEDIA, client, chunk_bytes=64)
        assert read(url_for("ok")) == (digest(data), len(data))
        for refused in ("html", "moved", "absent"):
            with pytest.raises(MediaReadError):
                read(url_for(refused))
        with pytest.raises(MediaLocationError):
            read("https://cdn.example.org/media/exercise-videos/ok/ok.mp4")
    assert all(url.startswith(MEDIA + "/") for url in seen)
    assert not any("elsewhere" in url for url in seen)


# ── the operator command ─────────────────────────────────────────────────────


def test_the_command_is_a_dry_run_unless_told_to_apply(db_factory, storage, monkeypatch, capsys):
    from app.scripts import backfill_video_content_hashes as command

    root, _ = storage
    monkeypatch.setattr(command, "SessionLocal", db_factory)
    before = snapshot(db_factory)

    assert command.main(["--media-root", str(root), "--media-base-url", MEDIA]) == 0
    dry = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert dry["applied"] is False and dry["recorded"] == 3
    assert snapshot(db_factory) == before

    assert command.main(["--media-root", str(root), "--media-base-url", MEDIA, "--apply"]) == 0
    applied = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert applied["applied"] is True and applied["recorded"] == 3
    assert snapshot(db_factory)["EX_A"][2] is not None


@pytest.mark.parametrize(
    "argv",
    [
        [],  # neither a media root nor --http
        ["--media-root", "x", "--http"],  # both
        ["--media-root", "x", "--media-base-url", "http://staging.uzcure.com/media"],  # not https
    ],
)
def test_the_command_refuses_an_unsafe_or_ambiguous_source(argv, monkeypatch, db_factory, capsys):
    from app.scripts import backfill_video_content_hashes as command

    monkeypatch.setattr(command, "SessionLocal", db_factory)
    monkeypatch.setattr(content, "configured_media_base_url", lambda: "")
    if "--media-base-url" not in argv:
        argv = [*argv, "--media-base-url", MEDIA]
    assert command.main(argv) == 2
