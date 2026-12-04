"""Real local sockets prove a slow peer cannot retain an import worker."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
import traceback

import pytest

from app.features.plan_generation.infrastructure import media_ingestion as media


@pytest.mark.parametrize("phase", ["headers", "body"])
def test_slow_drip_peer_is_stopped_at_import_deadline(monkeypatch, phase):
    stop = threading.Event()
    peer_closed = threading.Event()
    phase_started = threading.Event()
    drips = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            try:
                if phase == "headers":
                    self.connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: video/mp4\r\nX-Slow: ")
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Length", "1000")
                    self.end_headers()
                    self.wfile.write(b"\x00\x00\x00\x18ftypisom")
                    self.wfile.flush()
                phase_started.set()
                while not stop.wait(0.015):
                    self.connection.sendall(b"x")
                    drips.append(time.monotonic())
            except OSError:
                peer_closed.set()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    monkeypatch.setattr(media, "MAX_SECONDS", 0.6)
    monkeypatch.setattr(media, "public_addresses", lambda _host: ["8.8.8.8"])
    # Only the test connection is redirected to a controlled loopback server.
    # Production URL validation, TLS and DNS pinning are not bypassed in source.
    monkeypatch.setattr(media, "_connection", lambda _host, _address, timeout: http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=timeout))
    failures = []

    def run():
        try:
            media.import_video("https://media.example/slow.mp4")
        except BaseException as exc:
            failures.append(exc)

    importer = threading.Thread(target=run, daemon=True)
    started = time.monotonic()
    importer.start()
    assert phase_started.wait(2), "Controlled peer did not start the selected slow-drip phase"
    importer.join(1.4)
    escaped = importer.is_alive()
    elapsed = time.monotonic() - started
    stop.set()
    importer.join(1)
    server.shutdown()
    server.server_close()
    assert not escaped, f"{phase} slow drip retained the import worker for {elapsed:.3f}s beyond the 0.6s deadline"
    assert len(failures) == 1 and isinstance(failures[0], media.MediaImportError)
    print({"phase": phase, "elapsed": elapsed, "cause": repr(failures[0].__cause__), "peer_closed": peer_closed.is_set(), "drips": len(drips), "stack": traceback.format_tb(failures[0].__cause__.__traceback__) if failures[0].__cause__ else []})
    assert elapsed < 1.4


def test_slow_resolver_returns_at_deadline_without_unbounded_submission(monkeypatch):
    release = threading.Event()
    entered = threading.Event()
    def resolve(_host):
        entered.set()
        release.wait(2)
        return ["8.8.8.8"]
    monkeypatch.setattr(media, "MAX_SECONDS", 0.05)
    monkeypatch.setattr(media, "public_addresses", resolve)
    errors = []
    def run():
        try:
            media.import_video("https://media.example/slow.mp4")
        except BaseException as exc:
            errors.append(exc)
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    assert entered.wait(1)
    worker.join(0.4)
    escaped = worker.is_alive()
    release.set()
    worker.join(1)
    assert not escaped, "A stalled resolver retained the importing worker beyond the deadline"
    assert len(errors) == 1 and isinstance(errors[0], media.MediaImportError)


def test_stalled_resolvers_have_a_fixed_capacity_without_an_unbounded_queue(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    release = threading.Event()
    entered = []
    def resolve(_host):
        entered.append(True)
        release.wait(2)
        return ["8.8.8.8"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        monkeypatch.setattr(media, "_DNS_POOL", pool)
        monkeypatch.setattr(media, "_DNS_SLOTS", threading.BoundedSemaphore(4))
        monkeypatch.setattr(media, "public_addresses", resolve)
        try:
            for _ in range(4):
                with pytest.raises(media.MediaImportError, match="timed out"):
                    media._resolve_before_deadline("media.example", 0.03)
            with pytest.raises(media.MediaImportError, match="busy"):
                media._resolve_before_deadline("media.example", 0.03)
            assert len(entered) == 4
        finally:
            release.set()


def test_late_resolver_releases_the_slot_it_acquired(monkeypatch):
    from concurrent.futures import Future
    from types import SimpleNamespace
    pending = Future()
    pending.set_running_or_notify_cancel()
    original = threading.BoundedSemaphore(1)
    replacement = threading.BoundedSemaphore(1)
    monkeypatch.setattr(media, '_DNS_SLOTS', original)
    monkeypatch.setattr(media, '_DNS_POOL', SimpleNamespace(submit=lambda *args: pending))
    with pytest.raises(media.MediaImportError, match='timed out'):
        media._resolve_before_deadline('media.example', 0.001)
    monkeypatch.setattr(media, '_DNS_SLOTS', replacement)
    pending.set_result(['8.8.8.8'])
    assert original.acquire(blocking=False), 'the completed resolver leaked its original slot'
    assert replacement.acquire(blocking=False), 'the replacement pool must remain untouched'
