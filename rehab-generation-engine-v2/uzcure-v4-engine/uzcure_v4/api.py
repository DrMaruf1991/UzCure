"""HTTP API (stdlib only).  Run: python -m uzcure_v4.api

  GET  /health                       liveness + readiness only (no auth, no settings, no spend)
  POST /v1/plans                     {case, target_language?, languages?, known_identifiers?, patient_ref?, force?}
                                       languages: the translated languages to present (ru/uz-Latn/uz-Cyrl; absent = all)
                                       -> 202 {id, status, cached:false} new job · 200 {…, cached:true} identical earlier plan
                                       -> 503 + Retry-After when the queue is full · 400 invalid input · 401 no/bad token
  GET  /v1/plans/{id}/status         small polling payload: status, steps, error, release (poll this)
  GET  /v1/plans/{id}                the full job (100–600 KB): plan, localized (4 languages), review_items, accounting …
  GET  /v1/plans/{id}/text?lang=xx   the plan as plain text (patient language by default)
  POST /v1/plans {…, contract:"platform", deadline_s?}  a job under the UzCure platform contract (compact_v4)
  GET  /v1/plans/{id}/platform-offer  its exercise pool by need, evidence rows, evidence-gap texts, accounting,
                                       telemetry (per step: kind, model, seconds, tokens, cost; the build that ran it)
  POST /v1/plans/{id}/platform-answer {stage, user_message, policy_version, tool_schema?}
                                       -> {tool_input, report}: the platform's single request or VERIFY, no model call
  GET  /v1/meta                      engine version, build identity, stage models, settings (no secrets), registry, load, spend
  POST /v1/admin/reload-registry     re-read exercise_library (read-only) and rebuild the search index

With V4_REGISTRY_SOURCE=postgres and V4_REGISTRY_SYNC_INTERVAL_S > 0 a watcher thread does the same on its own
whenever the catalog fingerprint (rows and dose-review receipts) changed. A load that fails any check leaves the
registry in service, its files and its remembered fingerprint untouched; /v1/meta then shows `last_sync_error`.
  GET  /                             test page (only with V4_TEST_UI=1)

Auth: when V4_API_TOKEN is set every /v1 call needs `Authorization: Bearer <token>`. Without a token the service
refuses to listen on anything but loopback. Request bodies and case text are never logged.
"""
from __future__ import annotations

import hmac
import json
import logging
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import ENGINE_VERSION, core, engine
from .config import Settings
from .registry import Registry, load_catalog, verify_registry_integrity, write_atomic_snapshot
from .service import BadRequest, Conflict, NotFound, Overloaded, Service
from .store import make_store

log = logging.getLogger("uzcure_v4")
STATIC = Path(__file__).resolve().parent / "static"
MAX_BODY = 1_000_000
MAX_PLATFORM_BODY = 8_000_000
RETRY_AFTER_S = 30


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _describe(error: BaseException) -> str:
    """A failure as /v1/meta may show it. Only messages written by this service are quoted; a driver or OS error is
    named by its type (its text can carry a host, a role or a path)."""
    if isinstance(error, core.ProviderError):
        return f"ProviderError: {error.code}"
    if isinstance(error, (RuntimeError, ValueError, BadRequest)) and type(error).__module__.startswith(("builtins", "uzcure_v4")):
        return f"{type(error).__name__}: {str(error)[:300]}"
    state = getattr(error, "sqlstate", None)
    return type(error).__name__ + (f" (sqlstate {state})" if state else "")


class App:
    def __init__(self, settings: Settings, service: Service | None = None) -> None:
        self.s = settings
        core.configure(settings)
        self.lock = threading.Lock()
        self.reload_lock = threading.Lock()
        # The fingerprint of the rows IN SERVICE, taken in the same database snapshot as those rows
        # (registry.read_postgres_catalog). It is replaced only together with them, under self.lock.
        self._seen_fingerprint: str | None = None
        self._published_hash: str | None = None
        self._last_sync_error: str | None = None
        self._sync_times: dict[str, str | None] = {"last_check_at": None, "last_ok_at": None, "last_error_at": None}
        self._sync_stop = threading.Event()
        self._sync_thread: threading.Thread | None = None
        if service is None:
            catalog = load_catalog(settings)
            reg = self._verified_registry(catalog)
            self._seen_fingerprint = catalog.fingerprint or None
            if settings.openai_api_key:
                try:
                    reg.ensure_vectors()
                except core.ProviderError as e:  # provider down/out of credit at boot: serve ready:false, never crash-loop
                    log.warning("registry index not built at start (%s); /health ready:false, retried by the next job",
                                e.code)
            service = Service(settings, reg, make_store(settings))
        self.svc = service
        self._publish_latest()

    def _verified_registry(self, catalog) -> Registry:
        integrity = verify_registry_integrity(catalog.rows)
        if not integrity["ok"]:
            raise ValueError(f"registry_integrity_failed:{','.join(integrity['errors'])}")
        return Registry(catalog.rows, self.s.data_dir, sync_source=self.s.registry_source, catalog=catalog.info)

    def _publish_latest(self) -> None:
        """Write V4_REGISTRY_SNAPSHOT_FILE for the registry in service, once per version and only when that version
        is verified: integrity passed (it is in service) and, where an index is required, its vectors validated.
        A registry serving ready:false is published by a later check, after a job built its vectors."""
        path, reg = getattr(self.s, "registry_snapshot_file", ""), self.svc.reg
        content_hash, rows = getattr(reg, "content_hash", None), getattr(reg, "raw_rows", None)
        if not path or rows is None or not content_hash or content_hash == self._published_hash:
            return
        if self.s.openai_api_key and getattr(reg, "vecs", None) is None:
            return
        try:
            write_atomic_snapshot(path, rows)
            self._published_hash = content_hash
        except OSError as e:
            log.warning("verified registry snapshot not published (%s); the registry in service is unaffected", _describe(e))

    def reload_registry(self, *, force: bool = True) -> dict:
        """Load, verify, then swap. `force=False` is the watcher's check: nothing is loaded while the source still
        has the fingerprint of the rows in service."""
        if not self.reload_lock.acquire(blocking=False):
            raise BadRequest("a registry reload is already running")
        try:
            self._sync_times["last_check_at"] = _utc_now()
            catalog = load_catalog(self.s, unless_fingerprint=None if force else self._seen_fingerprint)
            if catalog.rows is None:
                reg, reloaded = self.svc.reg, False
            else:
                try:
                    reg = self._verified_registry(catalog)
                except ValueError as e:
                    raise BadRequest(str(e)) from None
                if self.s.openai_api_key:
                    reg.ensure_vectors()
                with self.lock:
                    self.svc.reg = reg          # persists and verifies registry-<hash>.jsonl first, or raises
                    self._seen_fingerprint = catalog.fingerprint or None
                reloaded = True
                log.info("registry swapped: rows=%s hash=%s receipts=%s", len(reg.rows), reg.content_hash[:16],
                         reg.receipts["valid"])
            self._last_sync_error = None
            self._sync_times["last_ok_at"] = self._sync_times["last_check_at"]
            self._publish_latest()
            return {**reg.status(), "reloaded": reloaded}
        except Exception as e:  # noqa: BLE001 - recorded for /v1/meta, then raised to the caller unchanged
            self._last_sync_error = _describe(e)
            self._sync_times["last_error_at"] = _utc_now()
            log.error("registry load refused, previous registry stays in service: %s", self._last_sync_error)
            raise
        finally:
            self.reload_lock.release()

    def start_registry_sync_watcher(self) -> threading.Thread | None:
        interval = float(getattr(self.s, "registry_sync_interval_s", 0) or 0)
        if self.s.registry_source != "postgres" or not self.s.database_url or interval <= 0:
            return None
        if self._sync_thread is not None and self._sync_thread.is_alive():
            return self._sync_thread
        self._sync_stop.clear()
        stop = self._sync_stop

        def _loop() -> None:
            log.info("registry sync watcher started (every %ss)", interval)
            while not stop.wait(interval):
                try:
                    self.reload_registry(force=False)
                except Exception as e:  # noqa: BLE001 - already recorded and logged; the next tick tries again
                    log.debug("registry sync check did not complete: %s", _describe(e))
            log.info("registry sync watcher stopped")

        self._sync_thread = threading.Thread(target=_loop, name="v4-registry-sync", daemon=True)
        self._sync_thread.start()
        return self._sync_thread

    def stop_registry_sync_watcher(self, wait_s: float = 0) -> None:
        self._sync_stop.set()
        thread = self._sync_thread
        if wait_s > 0 and thread is not None and thread is not threading.current_thread():
            thread.join(wait_s)

    def health(self) -> dict:
        st = self.svc.store.check()
        reg = self.svc.reg.status()
        ready = bool(self.s.openai_api_key) and reg["vectors_ready"] and st["ok"]
        return {"ok": True, "ready": ready, "engine_version": ENGINE_VERSION}

    def meta(self) -> dict:
        from .telemetry import CONTRACT as TELEMETRY_CONTRACT, stage_models
        return {"engine_version": ENGINE_VERSION, "settings": self.s.public(), "langs": core.LANGS,
                # the build serving this process and the model each kind of step is routed to (the platform's
                # budget prediction and its provider_selected record read these; no secret, no spend)
                "identity": {"engine_version": ENGINE_VERSION, "instance": self.s.instance_id,
                             "image_id": getattr(self.s, "image_id", None), "commit": getattr(self.s, "commit", None)},
                "stage_models": stage_models({**engine.V4_CFG, **self.s.engine}),
                "telemetry_contract": TELEMETRY_CONTRACT,
                # the registry IN SERVICE; a failed later load is stated beside it, never instead of it
                "registry": {**self.svc.reg.status(),
                             "legacy_bindings": self.svc.legacy_binding_status(),
                             "sync": {"interval_s": getattr(self.s, "registry_sync_interval_s", 0),
                                      "watcher_running": bool(self._sync_thread and self._sync_thread.is_alive()),
                                      "published_snapshot_hash": (self._published_hash or "")[:16] or None,
                                      **self._sync_times},
                             **({"last_sync_error": self._last_sync_error} if self._last_sync_error else {})},
                "store": self.svc.store.check(), "load": self.svc.load(),
                "spent_usd": round(core.spent(), 4), "budget_usd": self.s.budget_usd, "defaults": self.s.engine}


def make_handler(app: App):
    class H(BaseHTTPRequestHandler):
        server_version = "uzcure-v4"
        timeout = 30  # a slow or stalled client never holds a thread for long (audit A6)

        def log_message(self, fmt, *args):  # path and status only — never bodies
            log.info("%s %s", self.command, self.path.split("?")[0])

        def _send(self, code: int, body: bytes, ctype: str = "application/json", headers: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200, headers: dict | None = None) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode(), headers=headers)

        def _authorized(self) -> bool:
            if not app.s.api_token:
                return True
            got = self.headers.get("Authorization", "")
            return hmac.compare_digest(got.encode(), f"Bearer {app.s.api_token}".encode())

        def _body(self, limit: int = MAX_BODY):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise BadRequest("invalid Content-Length") from None
            if n < 0 or n > limit:
                raise BadRequest("body too large")
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise BadRequest("body is not valid JSON") from None

        def _guard(self, fn) -> None:
            """One place that turns every failure into a JSON answer — the handler never dies mid-response."""
            try:
                fn()
            except BadRequest as e:
                self._json({"error": str(e)}, 400)
            except NotFound:
                self._json({"error": "not found"}, 404)
            except Conflict as e:
                self._json({"error": str(e)}, 409)
            except Overloaded:
                self._json({"error": "busy: too many plans in progress, retry later", "retryable": True}, 503,
                           {"Retry-After": str(RETRY_AFTER_S)})
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:  # noqa: BLE001
                log.exception("unhandled error on %s %s", self.command, self.path.split("?")[0])
                try:
                    self._json({"error": "internal error"}, 500)
                except Exception:  # noqa: BLE001 - client already gone
                    pass

        def do_GET(self):
            self._guard(self._get)

        def do_POST(self):
            self._guard(self._post)

        def _get(self):
            u = urlparse(self.path)
            if u.path == "/health":
                return self._json(app.health())
            if u.path in ("/", "/index.html") and app.s.test_ui:
                return self._send(200, (STATIC / "index.html").read_bytes(), "text/html")
            if not u.path.startswith("/v1/"):
                return self._json({"error": "not found"}, 404)
            if not self._authorized():
                return self._json({"error": "unauthorized"}, 401)
            if u.path == "/v1/meta":
                return self._json(app.meta())
            parts = u.path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["v1", "plans"] and parts[3] == "platform-offer":
                return self._json(app.svc.platform_offer(parts[2]))
            if len(parts) in (3, 4) and parts[:2] == ["v1", "plans"]:
                if len(parts) == 4 and parts[3] == "status":
                    st = app.svc.get_status(parts[2])
                    return self._json(st) if st else self._json({"error": "not found"}, 404)
                job = app.svc.get(parts[2])
                if not job:
                    return self._json({"error": "not found"}, 404)
                if len(parts) == 4 and parts[3] == "text":
                    if job["status"] != "done":
                        return self._json({"error": f"job is {job['status']}"}, 409)
                    lang = (parse_qs(u.query).get("lang") or [job.get("target_language")])[0]
                    if lang not in core.LANGS:
                        return self._json({"error": "unknown lang"}, 400)
                    if job.get("plan") and lang not in (job.get("localized") or {}):
                        return self._json({"error": "language view not available"}, 409)
                    return self._send(200, engine.plan_as_text({**job, "target_language": lang}).encode(), "text/plain")
                if len(parts) == 3:
                    return self._json(job)
            return self._json({"error": "not found"}, 404)

        def _post(self):
            u = urlparse(self.path)
            if not u.path.startswith("/v1/"):
                return self._json({"error": "not found"}, 404)
            if not self._authorized():
                return self._json({"error": "unauthorized"}, 401)
            if u.path == "/v1/plans":
                if not app.s.openai_api_key:
                    return self._json({"error": "OPENAI_API_KEY is not configured"}, 503)
                job, cached = app.svc.submit(self._body())
                return self._json({"id": job["id"], "status": job["status"], "cached": cached}, 200 if cached else 202)
            parts = u.path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["v1", "plans"] and parts[3] == "platform-answer":
                # a VERIFY request carries the whole artifact (measured 172 KB) and its schema
                return self._json(app.svc.platform_answer(parts[2], self._body(MAX_PLATFORM_BODY)))
            if u.path == "/v1/admin/reload-registry":
                return self._json(app.reload_registry())
            return self._json({"error": "not found"}, 404)

    return H


class Server(ThreadingHTTPServer):
    daemon_threads = True  # request threads never block shutdown (audit A6)
    allow_reuse_address = True


def serve(settings: Settings | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    try:
        s = settings or Settings()
    except (ValueError, json.JSONDecodeError) as e:  # audit C9: a clear message instead of a traceback
        raise SystemExit(f"invalid configuration: {e}") from None
    if not s.api_token and s.host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("V4_API_TOKEN is required when V4_HOST is not loopback")
    app = App(s)
    app.start_registry_sync_watcher()
    h, m = app.health(), app.meta()
    log.info("uzcure-v4 %s registry=%s rows store=%s ready=%s recovered=%s listening on %s:%s", ENGINE_VERSION,
             m["registry"]["rows"], m["store"]["store"], h["ready"], app.svc.recovered, s.host, s.port)
    httpd = Server((s.host, s.port), make_handler(app))

    def stop(signum, _frame):  # audit A9: orderly stop; unfinished jobs are closed as SERVICE_RESTARTED next start
        log.info("signal %s: shutting down (in progress: %s)", signum, app.svc.load()["in_progress"])
        app.stop_registry_sync_watcher()
        threading.Thread(target=httpd.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    httpd.serve_forever()
    app.svc.pool.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    serve()
