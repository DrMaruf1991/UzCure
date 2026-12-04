"""Permission admission is bound to the exact URL actually contacted."""

import hashlib

import pytest

from app.features.plan_generation.infrastructure import media_ingestion as ingest
from tests.unit.test_confirmed_plan_media import MP4, fake_network, response


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def test_permission_bound_transport_refuses_changed_source_before_dns(monkeypatch):
    called = []
    monkeypatch.setattr(ingest, "_resolve_before_deadline", lambda *a: called.append(a))
    with pytest.raises(ingest.MediaImportError, match="permission"):
        ingest.import_video(
            "https://video.example/changed.mp4",
            permitted_source_sha256=digest("https://video.example/original.mp4"),
        )
    assert called == []


def test_permission_bound_transport_does_not_follow_unreviewed_redirect(monkeypatch):
    source = "https://video.example/original.mp4"
    connections = fake_network(
        monkeypatch,
        [response(302, {"Location": "https://other.example/changed.mp4"}), response()],
    )
    with pytest.raises(ingest.MediaImportError, match="permission"):
        ingest.import_video(source, permitted_source_sha256=digest(source))
    assert len(connections) == 1
    connections[0].close.assert_called_once()


def test_permission_bound_transport_preserves_exact_approved_url(monkeypatch):
    source = "https://video.example/original.mp4"
    connections = fake_network(monkeypatch, [response()])
    result = ingest.import_video(source, permitted_source_sha256=digest(source))
    assert result.content == MP4
    assert len(connections) == 1


def test_permission_bound_transport_compares_canonical_wire_url(monkeypatch):
    source = "https://video.example/видео.mp4"
    canonical, _ = ingest.validate_remote_url(source)
    connections = fake_network(monkeypatch, [response()])
    assert ingest.import_video(
        source, permitted_source_sha256=digest(canonical)
    ).content == MP4
    assert len(connections) == 1
