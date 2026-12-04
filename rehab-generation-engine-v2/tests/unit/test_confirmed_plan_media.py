"""Hermetic ingestion, exact revision confirmation and publication boundaries."""

import asyncio
import copy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.api import media_routes as routes
from app.features.plan_generation.application.media_binding import (
    confirmed_media,
    exercise_fingerprint,
    rebind_confirmed_media,
    rebind_positional_metadata,
    validate_video_edits,
)
from app.features.plan_generation.application.approval_use_case import _answer_media_questions, open_media_questions
from app.features.plan_generation.infrastructure import media_ingestion as ingest
from app.features.plan_generation.infrastructure import media_service as service
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from app.models.plan_media_import import PlanMediaImport
from app.models.user import User
from tests.features.plan_generation.api.test_approval import _synthetic_plan
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
from tests.fixture_schema import create_tables

PATH = "phases.0.exercises.0"
MP4 = b"\x00\x00\x00\x18ftypisom" + b"test-video" * 10
SCOPE = dict(job_id="media-job", doctor_id=7, clinic_id=1, patient_id=1, revision=0)


@pytest.fixture
def db(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(engine, PlanGenerationJob)
    create_tables(engine, PlanGenerationEpisode)
    # SqlJobRepo.get counts the job's manual_retry events and its recorded
    # calls in its SELECT.
    create_tables(engine, PlanGenerationEvent)
    create_tables(engine, PlanGenerationCall)
    create_tables(engine, PlanGenerationMedia)
    create_tables(engine, RehabPlan)
    create_tables(engine, PlanExercise)
    create_tables(engine, PlanMediaImport)
    # Every Add Video attempt is recorded (V3, doctor_media_url).
    from app.models.plan_media_url_submission import PlanMediaUrlSubmission

    create_tables(engine, PlanMediaUrlSubmission)
    create_tables(engine, User)
    session = Session(engine)
    session.add(User(id=7, role="doctor"))
    plan = _synthetic_plan()
    plan["__meta"]["safety"] = {
        "media_bindings": [{"claim_path": PATH, "media_state": "DOCTOR_MAY_ADD"}]
    }
    # As production stores a generated plan: its English master and four
    # current presentations (candidate_pipeline).
    plan = current_presentations(plan)
    session.add(
        PlanGenerationJob(
            id=SCOPE["job_id"],
            doctor_id=7,
            clinic_id=1,
            patient_id=1,
            request_hash="media-test",
            request_payload={},
            status="succeeded",
            edit_count=0,
            result_json=plan,
        )
    )
    session.commit()
    from tests.unit.media_permission_fixture import install_media_permissions
    from app.db.rls_session import (
        set_current_user, set_current_clinic, reset_current_user, reset_current_clinic,
    )
    install_media_permissions(session, url="https://video.example/movie.mp4", content=MP4)
    actor_token = set_current_user(7)
    clinic_token = set_current_clinic(1)
    monkeypatch.setattr(
        routes, "assert_patient_access", lambda db, user, patient_id, clinic_id: None
    )
    yield session
    reset_current_user(actor_token)
    reset_current_clinic(clinic_token)
    session.close()
    engine.dispose()


def preview(db, **changes):
    scope = {**SCOPE, **changes}
    _, fingerprint, _ = service.prepare_preview(
        db, source_url="https://video.example/movie.mp4", exercise_path=PATH, **scope
    )
    return service.persist_preview(
        db,
        source_url="https://video.example/movie.mp4",
        exercise_path=PATH,
        fingerprint=fingerprint,
        imported=ingest.ImportedMedia(MP4, "video/mp4"),
        **scope,
    )


def confirm(db, value, **changes):
    return asyncio.run(
        service.confirm_preview(
            db,
            asset_id=value["asset_id"],
            preview_token=value["preview_token"],
            exercise_path=PATH,
            **{**SCOPE, **changes},
        )
    )


def opened(db, value):
    """The Doctor opens the preview and records the explicit inspection.

    Reading the bytes alone never records inspection (media_service.record_inspection).
    """
    response = routes.read_content(
        db,
        job_id=SCOPE["job_id"],
        asset_id=value["asset_id"],
        user=SimpleNamespace(id=7, role="doctor"),
        clinic_id=1,
        range_header=None,
    )
    service.record_inspection(
        db, asset_id=value["asset_id"], preview_token=value["preview_token"],
        exercise_path=value.get("exercise_path", PATH),
        **{**SCOPE, "patient_id": value.get("patient_id", SCOPE["patient_id"]),
           "revision": value.get("edit_count", SCOPE["revision"])},
    )
    return response


def test_durable_confirmation_requires_open_preview_and_replays_without_new_revision(db):
    value = preview(db)
    assert preview(db)["asset_id"] == value["asset_id"]
    with pytest.raises(service.MediaBindingError, match="Open the demonstration"):
        confirm(db, value)
    assert opened(db, value).body == MP4
    first = confirm(db, value)
    assert first["edit_count"] == 1 and not first["replayed"]
    db.expire_all()
    again = confirm(db, value)
    assert again == {**first, "replayed": True}
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    exercise = job.result_json["phases"][0]["exercises"][0]
    assert confirmed_media(job.result_json, PATH, exercise)
    assert _answer_media_questions(copy.deepcopy(job.result_json), set()) == ([], [])
    assert db.query(PlanGenerationMedia).count() == 1
    raw = db.execute(text("SELECT content_base64, source_url FROM plan_generation_media")).first()
    assert "test-video" not in raw.content_base64 and "video.example" not in raw.source_url


@pytest.mark.parametrize(
    "change", [{"patient_id": 2}, {"clinic_id": 2}, {"doctor_id": 8}, {"revision": 2}]
)
def test_preview_cannot_cross_patient_clinic_doctor_or_revision(db, change):
    with pytest.raises(service.MediaBindingError):
        preview(db, **change)
    assert db.query(PlanGenerationMedia).count() == 0


@pytest.mark.parametrize("changed", ["revision", "exercise", "expiry", "token", "path"])
def test_confirm_refuses_stale_exercise_revision_expiry_and_token(db, changed):
    value = preview(db)
    opened(db, value)
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    if changed == "revision":
        job.edit_count = 1
    if changed == "exercise":
        result = copy.deepcopy(job.result_json)
        result["phases"][0]["exercises"][0]["reps"] = 4
        job.result_json = result
    if changed == "expiry":
        db.get(PlanGenerationMedia, value["asset_id"]).expires_at = datetime.now(
            timezone.utc
        ) - timedelta(seconds=1)
    if changed == "token":
        value["preview_token"] = "wrong-token"
    if changed == "path":
        db.get(PlanGenerationMedia, value["asset_id"]).exercise_path = "phases.1.exercises.0"
    db.commit()
    with pytest.raises(service.MediaBindingError):
        confirm(db, value)
    assert db.get(PlanGenerationMedia, value["asset_id"]).confirmed_at is None


def test_range_is_authenticated_before_bytes_or_headers_are_returned(db):
    value = preview(db)
    with pytest.raises(HTTPException) as error:
        routes.read_content(
            db,
            job_id=SCOPE["job_id"],
            asset_id=value["asset_id"],
            user=SimpleNamespace(id=7, role="doctor"),
            clinic_id=2,
            range_header="bytes=0-3",
        )
    assert error.value.status_code == 404
    response = routes.read_content(
        db,
        job_id=SCOPE["job_id"],
        asset_id=value["asset_id"],
        user=SimpleNamespace(id=7, role="doctor"),
        clinic_id=1,
        range_header="bytes=0-3",
    )
    assert response.status_code == 206 and response.body == MP4[:4]
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["content-range"] == f"bytes 0-3/{len(MP4)}"


def test_patient_cannot_read_draft_preview_even_with_patient_access(db):
    value = preview(db)
    with pytest.raises(HTTPException) as error:
        routes.read_content(
            db,
            job_id=SCOPE["job_id"],
            asset_id=value["asset_id"],
            user=SimpleNamespace(id=1, role="patient"),
            clinic_id=1,
            range_header=None,
        )
    assert error.value.status_code == 404


def test_content_digest_mismatch_is_refused_after_authorization(db):
    value = preview(db)
    asset = db.get(PlanGenerationMedia, value["asset_id"])
    asset.content_sha256 = "0" * 64
    db.commit()
    with pytest.raises(HTTPException) as error:
        opened(db, value)
    assert error.value.status_code == 403  # The immutable permission receipt detects tampering.
    assert db.get(PlanGenerationMedia, value["asset_id"]).previewed_at is None


def test_confirmed_media_requires_its_exact_approved_and_published_plan_exercise(db):
    value = preview(db)
    opened(db, value)
    confirmed = confirm(db, value)
    user = SimpleNamespace(id=1, role="patient")

    def read():
        from app.db.rls_session import set_current_user, reset_current_user
        token = set_current_user(user.id)
        try:
            return routes.read_content(
                db,
                job_id=SCOPE["job_id"],
                asset_id=value["asset_id"],
                user=user,
                clinic_id=1,
                range_header="bytes=-8",
            )
        finally:
            reset_current_user(token)

    with pytest.raises(HTTPException):
        read()
    plan = RehabPlan(
        id=1,
        clinic_id=1,
        patient_id=1,
        doctor_id=7,
        diagnosis="test",
        diagnosis_hash="test",
        is_approved=True,
        status="approved",
    )
    db.add(plan)
    db.add(
        PlanExercise(
            plan_id=1,
            clinic_id=1,
            exercise_name="Quad sets",
            exercise_id="test_media_001",
            video_url=confirmed["video_url"],
        )
    )
    db.get(PlanGenerationJob, SCOPE["job_id"]).plan_id = 1
    db.commit()
    with pytest.raises(HTTPException):
        read()  # approved is not yet patient-visible
    plan.status = "delivered"
    db.commit()
    assert read().body == MP4[-8:]
    exercise = db.query(PlanExercise).first()
    exercise.video_url = "https://different.example/other.mp4"
    db.commit()
    with pytest.raises(HTTPException):
        read()  # any other job/plan video is insufficient
    exercise.video_url = confirmed["video_url"]
    plan.patient_id = 2
    db.commit()
    with pytest.raises(HTTPException):
        read()


def test_pinned_connection_keeps_checked_address_even_if_hostname_changes(monkeypatch):
    create = Mock(return_value=object())
    monkeypatch.setattr(ingest.socket, "create_connection", create)
    connection = ingest._connection("video.example", "8.8.8.8", 3)
    connection._create_connection(("private-rebinding.example", 443), timeout=3)
    assert create.call_args.args[0] == ("8.8.8.8", 443)
    assert connection.host == "video.example" and connection._context.check_hostname


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, (0, 99, False)),
        ("bytes=3-9", (3, 9, True)),
        ("bytes=-5", (95, 99, True)),
        ("bytes=98-", (98, 99, True)),
        ("bytes=2-999", (2, 99, True)),
    ],
)
def test_ranges(value, expected):
    assert routes.byte_range(value, 100) == expected


@pytest.mark.parametrize("value", ["bytes=100-", "bytes=4-2", "bytes=-0", "bytes=0-1,3-4", "abc"])
def test_invalid_ranges(value):
    with pytest.raises(HTTPException) as error:
        routes.byte_range(value, 100)
    assert error.value.status_code == 416


@pytest.mark.parametrize(
    "url",
    [
        "http://video.example/a",
        "https://u:p@video.example/a",
        "https://localhost/a",
        "https://host.local/a",
        "https://video.example:444/a",
        "file:///tmp/a",
        "https://video.example/a#x",
        "https://[fe80::1%25eth0]/a",
    ],
)
def test_unsafe_url_shapes(url):
    with pytest.raises(ingest.MediaImportError):
        ingest.validate_remote_url(url)


@pytest.mark.parametrize(
    "ip", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "::1", "fc00::1", "::ffff:127.0.0.1"]
)
def test_private_dns_and_mixed_answers_fail_closed(monkeypatch, ip):
    monkeypatch.setattr(
        ingest.socket,
        "getaddrinfo",
        lambda *a, **k: [
            (None, None, None, None, ("8.8.8.8", 443)),
            (None, None, None, None, (ip, 443)),
        ],
    )
    with pytest.raises(ingest.MediaImportError):
        ingest.public_addresses("video.example")


def fake_network(monkeypatch, responses):
    monkeypatch.setattr(ingest, "public_addresses", lambda host: ["8.8.8.8"])
    connections = []

    def connect(host, address, timeout):
        response = responses.pop(0)
        connection = Mock()
        connection.getresponse.return_value = response
        connections.append(connection)
        assert tuple(address) == ("8.8.8.8",) and timeout <= 5
        return connection

    monkeypatch.setattr(ingest, "_connection", connect)
    return connections


def response(status=200, headers=None, body=MP4):
    from io import BytesIO

    reader = BytesIO(body)
    value = Mock(status=status)
    value.getheader.side_effect = lambda key: (headers or {"Content-Type": "video/mp4"}).get(key)
    value.read.side_effect = reader.read
    value.read1.side_effect = reader.read1
    return value


def test_direct_video_download_is_bounded_and_does_not_forward_credentials(monkeypatch):
    connections = fake_network(monkeypatch, [response()])
    assert ingest.import_video("https://video.example/a.mp4").content == MP4
    assert "Authorization" not in connections[0].request.call_args.kwargs["headers"]
    connections[0].close.assert_called_once()


@pytest.mark.parametrize(
    "reply",
    [
        response(headers={"Content-Type": "text/html"}),
        response(
            headers={"Content-Type": "video/mp4", "Content-Length": str(ingest.MAX_MEDIA_BYTES + 1)}
        ),
        response(body=b"not an mp4"),
    ],
)
def test_html_oversize_and_mismatched_container_rejected(monkeypatch, reply):
    fake_network(monkeypatch, [reply])
    with pytest.raises(ingest.MediaImportError):
        ingest.import_video("https://video.example/a.mp4")


def test_stream_without_content_length_still_obeys_cap(monkeypatch):
    monkeypatch.setattr(ingest, "MAX_MEDIA_BYTES", 20)
    fake_network(monkeypatch, [response()])
    with pytest.raises(ingest.MediaImportError):
        ingest.import_video("https://video.example/a.mp4")


def test_redirect_destination_is_revalidated(monkeypatch):
    connections = fake_network(
        monkeypatch, [response(302, {"Location": "https://localhost/private"})]
    )
    with pytest.raises(ingest.MediaImportError):
        ingest.import_video("https://video.example/a.mp4")
    assert len(connections) == 1


def test_unicode_path_and_query_are_encoded_before_an_http_request(monkeypatch):
    connections = fake_network(monkeypatch, [response()])
    ingest.import_video("https://video.example/видео.mp4?name=yo‘riq")
    target = connections[0].request.call_args.args[1]
    assert target == "/%D0%B2%D0%B8%D0%B4%D0%B5%D0%BE.mp4?name=yo%E2%80%98riq"
    assert target.isascii()


def test_short_declared_download_is_not_persisted_as_a_complete_video(monkeypatch):
    fake_network(monkeypatch, [response(headers={"Content-Type": "video/mp4", "Content-Length": str(len(MP4) + 1)})])
    with pytest.raises(ingest.MediaImportError, match="complete file"):
        ingest.import_video("https://video.example/a.mp4")


def test_whole_plan_edit_cannot_bypass_preview_confirmation():
    original = _synthetic_plan()
    edited = copy.deepcopy(original)
    edited["phases"][0]["exercises"][0]["video_url"] = "https://video.example/a.mp4"
    with pytest.raises(ValueError):
        validate_video_edits(original, edited)
    # RG-5: the edited URL answers nothing; the question stays open.
    assert open_media_questions(
        {
            **edited,
            "__meta": {
                "safety": {
                    "media_bindings": [{"claim_path": PATH, "media_state": "DOCTOR_MAY_ADD"}]
                }
            },
        }
    )


def test_deletion_moves_questions_registry_clamps_and_confirmation_with_exercise():
    original = _synthetic_plan()
    rows = original["phases"][0]["exercises"]
    rows.append({"name": "Second exercise", "reps": 4, "video_url": "https://app.example/media"})
    original["__meta"]["exercise_provenance"].append(
        {"phase_number": 1, "index": 1, "exercise_id": "SECOND"}
    )
    original["__meta"]["safety"] = {
        "media_bindings": [
            {"claim_path": PATH, "media_state": "DOCTOR_MAY_ADD"},
            {"claim_path": "phases.0.exercises.1", "media_state": "DOCTOR_MAY_ADD"},
        ],
        "clamps": [{"exercise_id": "SECOND", "changes": ["reps 2->4"]}],
    }
    original["__meta"]["confirmed_media"] = {
        "phases.0.exercises.1": {
            "asset_id": "a",
            "url": rows[1]["video_url"],
            "exercise_fingerprint": exercise_fingerprint(rows[1]),
        }
    }
    edited = copy.deepcopy(original)
    edited["phases"][0]["exercises"].pop(0)
    rebind_positional_metadata(original, edited)
    rebind_confirmed_media(original, edited)
    assert edited["__meta"]["safety"]["media_bindings"] == [
        {"claim_path": PATH, "media_state": "DOCTOR_MAY_ADD"}
    ]
    assert (
        next(x for x in edited["__meta"]["exercise_provenance"] if x["phase_number"] == 1)[
            "exercise_id"
        ]
        == "SECOND"
    )
    assert confirmed_media(edited, PATH, edited["phases"][0]["exercises"][0])
    assert original["__meta"]["exercise_provenance"][0]["exercise_id"] != "SECOND"


def test_missing_video_acceptance_remains_valid_without_ingestion():
    result = _synthetic_plan()
    result["__meta"]["safety"] = {
        "media_bindings": [{"claim_path": PATH, "media_state": "DOCTOR_MAY_ADD"}]
    }
    assert _answer_media_questions(result, {PATH}) == ([], [PATH])


def test_ambiguous_identical_rows_never_silently_erase_media_questions():
    original = _synthetic_plan()
    exercise = copy.deepcopy(original["phases"][0]["exercises"][0])
    original["phases"][0]["exercises"] = [exercise, copy.deepcopy(exercise)]
    original["__meta"]["safety"] = {
        "media_bindings": [{"claim_path": PATH, "media_state": "DOCTOR_MAY_ADD"}]
    }
    edited = copy.deepcopy(original)
    rebind_positional_metadata(original, edited)
    assert {entry["claim_path"] for entry in edited["__meta"]["safety"]["media_bindings"]} == {
        PATH,
        "phases.0.exercises.1",
    }


def test_existing_video_cannot_be_transferred_to_a_differently_named_movement():
    original = _synthetic_plan()
    original["phases"][0]["exercises"][0]["video_url"] = "https://media.example/old.mp4"
    edited = copy.deepcopy(original)
    edited["phases"][0]["exercises"][0]["name"] = "A different movement"
    with pytest.raises(ValueError):
        validate_video_edits(original, edited)


def test_the_plans_own_binding_says_which_exercise_who_confirmed_and_what_was_checked(db):
    """A doctor-added demonstration is attributable from the plan itself: the
    registry exercise it belongs to, the plan revision, the media id and URL,
    who confirmed it and when, and what validation it passed (2026-09-26).
    It stays plan-scoped: nothing here writes to the global registry."""
    value = preview(db)
    opened(db, value)
    confirm(db, value)
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    binding = job.result_json["__meta"]["confirmed_media"][PATH]
    provenance = next(
        (
            row["exercise_id"]
            for row in job.result_json["__meta"].get("exercise_provenance") or []
            if int(row.get("phase_number", 0)) == int(job.result_json["phases"][0].get("phase_number", 1))
            and int(row.get("index", -1)) == 0
        ),
        None,
    )
    asset = db.query(PlanGenerationMedia).one()
    assert binding["asset_id"] == asset.id
    assert binding["confirmed_revision"] == 1
    assert binding["doctor_id"] == 7
    assert binding["exercise_id"] == provenance
    assert binding["content_type"] == "video/mp4"
    assert binding["source_url_sha"] == asset.source_url_sha
    assert binding["previewed_at"] and binding["confirmed_at"]
    assert binding["association"] == "doctor_confirmed_preview"
