"""Permission expiry bounds actual transport work, independently of its size cap."""

from datetime import datetime, timedelta, timezone

import pytest

from app.features.plan_generation.infrastructure import media_ingestion as media
from tests.unit.test_confirmed_plan_media import MP4, fake_network, response, db as media_db

db = media_db


@pytest.fixture
def clock(monkeypatch):
    now = [datetime(2026, 10, 8, tzinfo=timezone.utc)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0]

    monkeypatch.setattr(media, "datetime", Clock, raising=False)
    return now


def test_expired_permission_stops_before_dns(monkeypatch, clock):
    calls = []
    monkeypatch.setattr(media, "_resolve_before_deadline", lambda *a: calls.append(a))
    with pytest.raises(media.MediaImportError, match="permission"):
        media.import_video("https://video.example/a.mp4", permission_expires_at=clock[0])
    assert calls == []


def test_permission_expiring_in_dns_stops_before_connection(monkeypatch, clock):
    expires = clock[0] + timedelta(seconds=1)
    calls = []

    def resolve(*_args):
        clock[0] = expires
        return ["8.8.8.8"]

    monkeypatch.setattr(media, "_resolve_before_deadline", resolve)
    monkeypatch.setattr(media, "_connection", lambda *a: calls.append(a))
    with pytest.raises(media.MediaImportError, match="permission"):
        media.import_video("https://video.example/a.mp4", permission_expires_at=expires)
    assert calls == []


def test_permission_is_checked_before_each_body_read(monkeypatch, clock):
    expires = clock[0] + timedelta(seconds=1)
    reply = response()
    original = reply.read1.side_effect

    def read(size):
        content = original(size)
        clock[0] = expires
        return content

    reply.read1.side_effect = read
    fake_network(monkeypatch, [reply])
    with pytest.raises(media.MediaImportError, match="permission"):
        media.import_video("https://video.example/a.mp4", permission_expires_at=expires)
    assert reply.read1.call_count == 1


def test_valid_server_permission_deadline_preserves_download(monkeypatch, clock):
    fake_network(monkeypatch, [response()])
    result = media.import_video(
        "https://video.example/a.mp4", permission_expires_at=clock[0] + timedelta(seconds=10)
    )
    assert result.content == MP4


@pytest.mark.parametrize("phase", ["connection", "request", "redirect"])
def test_expiry_prevents_the_next_network_operation(monkeypatch, clock, phase):
    from unittest.mock import Mock

    expires = clock[0] + timedelta(seconds=1)
    resolve = Mock(return_value=["8.8.8.8"])
    connection = Mock()
    reply = response(302, {"Location": "https://video.example/next.mp4"})
    connection.getresponse.return_value = reply

    def expire(*_args, **_kwargs):
        clock[0] = expires

    def connect(*_args):
        if phase == "connection":
            expire()
        return connection

    if phase == "request":
        connection.request.side_effect = expire
    elif phase == "redirect":
        original_header = reply.getheader.side_effect

        def header(name):
            if name == "Location":
                expire()
            return original_header(name)

        reply.getheader.side_effect = header
    monkeypatch.setattr(media, "_resolve_before_deadline", resolve)
    monkeypatch.setattr(media, "_connection", connect)
    with pytest.raises(media.MediaImportError, match="permission"):
        media.import_video("https://video.example/a.mp4", permission_expires_at=expires)
    assert resolve.call_count == 1
    assert connection.request.call_count == (0 if phase == "connection" else 1)
    assert connection.getresponse.call_count == (1 if phase == "redirect" else 0)


def test_naive_permission_deadline_fails_before_network(monkeypatch, clock):
    calls = []
    monkeypatch.setattr(media, "_resolve_before_deadline", lambda *a: calls.append(a))
    with pytest.raises(media.MediaImportError, match="permission"):
        media.import_video(
            "https://video.example/a.mp4", permission_expires_at=clock[0].replace(tzinfo=None)
        )
    assert calls == []


@pytest.mark.parametrize("phase", ["headers", "body"])
def test_known_permission_expiry_interrupts_a_real_slow_connection(monkeypatch, phase):
    import http.client
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    import time

    stop = threading.Event()
    entered = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            try:
                if phase == "headers":
                    self.connection.sendall(
                        b"HTTP/1.1 200 OK\r\nContent-Type: video/mp4\r\nX-Slow: "
                    )
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.end_headers()
                    self.wfile.write(MP4)
                    self.wfile.flush()
                entered.set()
                while not stop.wait(0.01):
                    self.connection.sendall(b"x")
            except OSError:
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    monkeypatch.setattr(media, "MAX_SECONDS", 5)
    monkeypatch.setattr(media, "public_addresses", lambda _host: ["8.8.8.8"])
    monkeypatch.setattr(
        media,
        "_connection",
        lambda _host, _addresses, timeout: http.client.HTTPConnection(
            "127.0.0.1", server.server_port, timeout=timeout
        ),
    )
    errors = []

    def run():
        try:
            media.import_video(
                "https://video.example/slow.mp4",
                permission_expires_at=datetime.now(timezone.utc) + timedelta(seconds=0.2),
            )
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=run, daemon=True)
    start = time.monotonic()
    worker.start()
    try:
        assert entered.wait(1), "Controlled transport never entered its slow phase"
        worker.join(1)
        assert not worker.is_alive(), "Permission expiry did not interrupt the active transport"
        assert time.monotonic() - start < 1.2
        assert len(errors) == 1 and isinstance(errors[0], media.MediaImportError)
    finally:
        stop.set()
        worker.join(1)
        server.shutdown()
        server.server_close()


def test_route_passes_earliest_server_authority_deadline_after_releasing_db(db, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from app.db.rls_session import set_current_user, reset_current_user
    from app.features.plan_generation.api import media_routes as routes
    from app.features.plan_generation.infrastructure.source_permission_repo import (
        SourcePermissionRepository,
        PermissionDraft,
    )
    from app.models.source_permission import SourcePermissionGrant, SourcePermissionResource
    from tests.unit.test_confirmed_plan_media import SCOPE, PATH

    expires = datetime.now(timezone.utc) + timedelta(minutes=2)
    token = set_current_user(900)
    try:
        repo = SourcePermissionRepository(db)
        head = (
            db.query(SourcePermissionGrant)
            .join(SourcePermissionResource)
            .filter(SourcePermissionResource.resource_id.is_(None))
            .one()
        )
        prior = repo.read_grant(head.id)
        repo.issue(
            head.resource_id,
            PermissionDraft(
                layer=prior.layer,
                scope=prior.scope,
                state="approved",
                valid_from=prior.valid_from,
                expires_at=expires,
                permissions=prior.permissions,
                obligations=prior.obligations,
                authority_basis="contract",
                evidence_reference="synthetic-short-lived-access",
                evidence_sha256="c" * 64,
                reason_reference="synthetic-expiry-review",
            ),
            grant_id=head.id,
            expected_revision=prior.revision,
        )
        db.commit()
    finally:
        reset_current_user(token)
    observed = []

    def download(_url, **authority):
        observed.append((authority["permission_expires_at"], db.in_transaction()))
        return media.ImportedMedia(MP4, "video/mp4")

    monkeypatch.setattr(routes, "import_video", download)
    result = asyncio.run(
        routes.preview_video(
            SCOPE["job_id"],
            routes.PreviewRequest(
                source_url="https://video.example/movie.mp4",
                exercise_path=PATH,
                expected_patient_id=1,
                expected_edit_count=0,
            ),
            user=SimpleNamespace(id=7, role="doctor"),
            clinic_id=1,
            db=db,
        )
    )
    assert result["asset_id"]
    assert observed == [(expires, False)]
