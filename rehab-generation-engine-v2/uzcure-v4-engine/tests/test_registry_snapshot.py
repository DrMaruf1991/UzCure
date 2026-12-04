from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from uzcure_v4 import service as service_mod
from uzcure_v4.api import App, Server, make_handler
from uzcure_v4.config import Settings
from uzcure_v4.registry import Registry, rows_from_file, shown_name
from uzcure_v4.service import Conflict, Service
from uzcure_v4.store import MemoryStore

FIXTURE = Path(__file__).parent / "fixtures" / "registry_sample.jsonl"


class DeferredPool:
    def submit(self, fn, *args):
        self.pending = fn, args

    def shutdown(self, wait=True, cancel_futures=False):
        pass


def _mutated_rows(suffix: str) -> list[dict]:
    rows = rows_from_file(FIXTURE)
    rows[0]["canonical_name"] += f" {suffix}"
    return rows


def _make_done_platform_job(job_id: str, exercise_ids: list[str], *, registry_hash="ABSENT",
                            offered_ids: list[str] | None = None) -> dict:
    job = {
        "id": job_id,
        "request_key": f"rk-{job_id}",
        "contract": "platform",
        "status": "done",
        "assess": {"condition_codes": []},
        "plan": {
            "phases": [
                {
                    "from_day": 1,
                    "to_day": 7,
                    "progression": {"source_ids": []},
                    "exercises": [
                        {
                            "exercise_id": eid,
                            "need_id": "n1",
                            "sets": 2,
                            "reps": 10,
                            "duration_minutes": None,
                            "days_per_week": 3,
                            "sessions_per_day": 1,
                            "side": "both",
                            "hold_seconds": None,
                        }
                        for eid in exercise_ids
                    ],
                }
            ]
        },
        "offered_by_need": {"n1": list(offered_ids if offered_ids is not None else exercise_ids)},
    }
    if registry_hash != "ABSENT":
        job["registry_hash"] = registry_hash
    return job


class RegistrySnapshotTests(unittest.TestCase):
    def test_queued_job_and_restarted_platform_answer_preserve_original_registry_and_require_explicit_legacy_config(self):
        with tempfile.TemporaryDirectory() as directory:
            rows = rows_from_file(FIXTURE)
            original = Registry(rows, directory)
            first_eid = rows[0]["exercise_id"]
            seen = []

            def runner(case, cfg, registry, steps, job, **kwargs):
                seen.append(registry.content_hash)
                job["plan"] = {"phases": [{"exercises": [{"exercise_id": first_eid}]}]}
                job["offered_by_need"] = {"n1": [first_eid]}

            # Without V4_LEGACY_REGISTRY_HASH: no legacy marker is created, new jobs capture original hash
            unconfigured = Settings(data_dir=directory)
            store = MemoryStore()
            svc = Service(unconfigured, original, store, runner=runner)
            svc.pool.shutdown()
            svc.pool = DeferredPool()
            self.assertIsNone(svc.legacy_registry_hash)
            self.assertFalse((Path(directory) / "legacy-registry-hash").exists())

            job, _ = svc.submit({"case": "Synthetic adult knee rehabilitation case for consistency.", "contract": "platform"})
            replacement = Registry(_mutated_rows("changed"), directory)
            svc.reg = replacement
            fn, args = svc.pool.pending
            fn(*args)

            self.assertEqual(seen, [original.content_hash])
            self.assertEqual(store.get(job["id"])["registry_hash"], original.content_hash)
            self.assertNotEqual(original.content_hash, replacement.content_hash)

            # Restarted WITHOUT V4_LEGACY_REGISTRY_HASH: per-job registry_hash still works, legacy job gets Conflict
            restarted_unconfigured = Service(unconfigured, replacement, store)
            try:
                with patch("uzcure_v4.platform.answer", return_value={}) as answer:
                    restarted_unconfigured.platform_answer(job["id"], {"stage": "VERIFY", "policy_version": "test"})
                    view = answer.call_args.args[1]
                    self.assertEqual(view.content_hash, original.content_hash)
                    self.assertIn(first_eid, view.by_id)
                    self.assertEqual(shown_name(view, view.by_id[first_eid], []),
                                     shown_name(original, original.by_id[first_eid], []))

                legacy = dict(store.get(job["id"]))
                legacy.pop("registry_hash")
                legacy["id"] = "legacy-job-1"
                store.save(legacy)
                with self.assertRaises(Conflict):
                    restarted_unconfigured.platform_answer("legacy-job-1", {"stage": "VERIFY", "policy_version": "test"})
            finally:
                restarted_unconfigured.pool.shutdown()

            # Explicit pre-sync boot WITH V4_LEGACY_REGISTRY_HASH == original creates atomic marker,
            # and post-sync restart answers verified legacy job with original baseline.
            configured = Settings(data_dir=directory, legacy_registry_hash=original.content_hash)
            presync = Service(configured, original, store)
            try:
                self.assertEqual(presync.legacy_registry_hash, original.content_hash)
                marker = Path(directory) / "legacy-registry-hash"
                self.assertTrue(marker.exists())
                self.assertEqual(marker.read_text(encoding="ascii").strip(), original.content_hash)
            finally:
                presync.pool.shutdown()

            restarted_configured = Service(configured, replacement, store)
            try:
                with patch("uzcure_v4.platform.answer", return_value={}) as answer:
                    restarted_configured.platform_answer("legacy-job-1", {"stage": "VERIFY", "policy_version": "test"})
                    self.assertEqual(answer.call_args.args[1].content_hash, original.content_hash)
            finally:
                restarted_configured.pool.shutdown()

    def test_never_silently_infers_startup_registry_as_legacy_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            replacement = Registry(_mutated_rows("synced"), directory)
            store = MemoryStore()
            store.save(_make_done_platform_job("legacy-1", [replacement.raw_rows[0]["exercise_id"]]))

            # Fresh volume, no V4_LEGACY_REGISTRY_HASH: refuses legacy fallback, creates no marker
            svc = Service(Settings(data_dir=directory), replacement, store)
            try:
                self.assertIsNone(svc.legacy_registry_hash)
                self.assertFalse((Path(directory) / "legacy-registry-hash").exists())
                with self.assertRaises(Conflict):
                    svc.platform_answer("legacy-1", {"stage": "VERIFY", "policy_version": "test"})
            finally:
                svc.pool.shutdown()

            # Even if a pre-existing valid marker sits on disk, without V4_LEGACY_REGISTRY_HASH it is not trusted
            (Path(directory) / "legacy-registry-hash").write_text(replacement.content_hash, encoding="ascii")
            svc2 = Service(Settings(data_dir=directory), replacement, store)
            try:
                self.assertIsNone(svc2.legacy_registry_hash)
                with self.assertRaises(Conflict):
                    svc2.platform_answer("legacy-1", {"stage": "VERIFY", "policy_version": "test"})
            finally:
                svc2.pool.shutdown()

    def test_bad_or_mismatched_legacy_marker_never_crashes_boot_and_causes_conflict_only_for_legacy_jobs(self):
        cases = [
            ("empty", b""),
            ("truncated", b"032a700446cde8c9"),
            ("non_hex", ("z" * 64).encode("ascii")),
            ("binary_garbage", b"\xff\xfe\x00\x01corrupt"),
            ("mismatched_hash", ("a" * 64).encode("ascii")),
        ]
        for label, payload in cases:
            with self.subTest(marker=label), tempfile.TemporaryDirectory() as directory:
                original = Registry(rows_from_file(FIXTURE), directory)
                first_eid = original.raw_rows[0]["exercise_id"]
                marker = Path(directory) / "legacy-registry-hash"
                marker.write_bytes(payload)

                store = MemoryStore()
                store.save(_make_done_platform_job("legacy-job", [first_eid]))
                store.save(_make_done_platform_job("current-job", [first_eid], registry_hash=original.content_hash))

                # Must boot cleanly BOTH with and without V4_LEGACY_REGISTRY_HASH
                for configured_hash in (None, original.content_hash):
                    svc = Service(Settings(data_dir=directory, legacy_registry_hash=configured_hash), original, store)
                    try:
                        self.assertIsNone(svc.legacy_registry_hash)
                        with self.assertRaises(Conflict):
                            svc.platform_answer("legacy-job", {"stage": "VERIFY", "policy_version": "test"})
                        with patch("uzcure_v4.platform.answer", return_value={"ok": True}) as answer:
                            out = svc.platform_answer("current-job", {"stage": "VERIFY", "policy_version": "test"})
                            self.assertEqual(out, {"ok": True})
                            self.assertEqual(answer.call_args.args[1].content_hash, original.content_hash)
                    finally:
                        svc.pool.shutdown()

    def test_invalid_configured_legacy_hash_boots_and_returns_conflict(self):
        with tempfile.TemporaryDirectory() as directory:
            original = Registry(rows_from_file(FIXTURE), directory)
            store = MemoryStore()
            store.save(_make_done_platform_job("legacy-job", [original.raw_rows[0]["exercise_id"]]))
            settings = Settings(data_dir=directory, legacy_registry_hash="032a700446cde8c9")
            self.assertIsNone(settings.public()["legacy_registry_hash"])
            svc = Service(settings, original, store)
            try:
                self.assertIsNone(svc.legacy_registry_hash)
                self.assertFalse((Path(directory) / "legacy-registry-hash").exists())
                with self.assertRaises(Conflict):
                    svc.platform_answer("legacy-job", {"stage": "VERIFY", "policy_version": "test"})
            finally:
                svc.pool.shutdown()

    def test_refuses_marker_creation_when_startup_registry_disagrees_with_configured_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            original = Registry(rows_from_file(FIXTURE), directory)
            replacement = Registry(_mutated_rows("post-sync"), directory)
            first_eid = original.raw_rows[0]["exercise_id"]
            store = MemoryStore()
            store.save(_make_done_platform_job("legacy-job", [first_eid]))
            settings = Settings(data_dir=directory, legacy_registry_hash=original.content_hash)

            # Snapshot for original is NOT yet on disk: boot succeeds, marker is NOT created, legacy answer -> Conflict
            svc = Service(settings, replacement, store)
            try:
                self.assertFalse((Path(directory) / "legacy-registry-hash").exists())
                self.assertIsNone(svc.legacy_registry_hash)
                with self.assertRaises(Conflict):
                    svc.platform_answer("legacy-job", {"stage": "VERIFY", "policy_version": "test"})
            finally:
                svc.pool.shutdown()

            # Once archived verified snapshot IS placed on disk: still refuses to create marker from mismatched
            # startup registry, but answers legacy job using the verified archived snapshot.
            original.persist_snapshot()
            svc2 = Service(settings, replacement, store)
            try:
                self.assertFalse((Path(directory) / "legacy-registry-hash").exists())
                self.assertEqual(svc2.legacy_registry_hash, original.content_hash)
                with patch("uzcure_v4.platform.answer", return_value={"ok": True}) as answer:
                    svc2.platform_answer("legacy-job", {"stage": "VERIFY", "policy_version": "test"})
                    self.assertEqual(answer.call_args.args[1].content_hash, original.content_hash)
            finally:
                svc2.pool.shutdown()

    def test_legacy_job_with_exercise_id_absent_from_baseline_is_refused_with_conflict(self):
        with tempfile.TemporaryDirectory() as directory:
            original = Registry(rows_from_file(FIXTURE), directory)
            first_eid = original.raw_rows[0]["exercise_id"]
            store = MemoryStore()
            store.save(_make_done_platform_job("legacy-unknown-plan", ["NON_EXISTENT_EXERCISE_999"]))
            store.save(_make_done_platform_job("legacy-unknown-offer", [first_eid],
                                               offered_ids=[first_eid, "SYNCED_ONLY_EXERCISE_999"]))
            settings = Settings(data_dir=directory, legacy_registry_hash=original.content_hash)
            svc = Service(settings, original, store)
            try:
                with self.assertRaises(Conflict):
                    svc.platform_answer("legacy-unknown-plan", {"stage": "VERIFY", "policy_version": "test"})
                with self.assertRaises(Conflict):
                    svc.platform_answer("legacy-unknown-offer", {"stage": "VERIFY", "policy_version": "test"})
            finally:
                svc.pool.shutdown()

    def test_missing_truncated_corrupt_or_malformed_snapshots_return_conflict_and_http_409(self):
        with tempfile.TemporaryDirectory() as directory:
            original = Registry(rows_from_file(FIXTURE), directory)
            original.persist_snapshot()
            replacement = Registry(_mutated_rows("v2"), directory)
            first_eid = original.raw_rows[0]["exercise_id"]

            # 1. Truncated snapshot
            trunc_reg = Registry(_mutated_rows("trunc"), directory)
            trunc_reg.persist_snapshot()
            trunc_path = Path(directory) / f"registry-{trunc_reg.content_hash}.jsonl"
            raw = trunc_path.read_text(encoding="utf-8")
            trunc_path.write_text(raw[: len(raw) // 2], encoding="utf-8")

            # 2. Tampered hash mismatch snapshot
            tamper_reg = Registry(_mutated_rows("tamper"), directory)
            tamper_reg.persist_snapshot()
            tamper_path = Path(directory) / f"registry-{tamper_reg.content_hash}.jsonl"
            tampered = _mutated_rows("tampered-different")
            tamper_path.write_text("\n".join(json.dumps(r) for r in tampered), encoding="utf-8")

            # 3. Invalid row (null exercise_id) in snapshot
            null_id_hash = "c" * 64
            (Path(directory) / f"registry-{null_id_hash}.jsonl").write_text(
                json.dumps({"exercise_id": None, "canonical_name": "bad"}) + "\n", encoding="utf-8"
            )

            store = MemoryStore()
            store.save(_make_done_platform_job("job-missing", [first_eid], registry_hash="b" * 64))
            store.save(_make_done_platform_job("job-trunc", [first_eid], registry_hash=trunc_reg.content_hash))
            store.save(_make_done_platform_job("job-tamper", [first_eid], registry_hash=tamper_reg.content_hash))
            store.save(_make_done_platform_job("job-null-id", [first_eid], registry_hash=null_id_hash))
            store.save(_make_done_platform_job("job-bad-hash", [first_eid], registry_hash="not-a-sha256"))
            store.save(_make_done_platform_job("job-empty-hash", [first_eid], registry_hash=""))
            store.save(_make_done_platform_job("job-good-old", [first_eid], registry_hash=original.content_hash))

            settings = Settings(openai_api_key="sk-test", api_token="tok", data_dir=directory,
                                registry_source="file", registry_file=str(FIXTURE),
                                legacy_registry_hash=original.content_hash)
            svc = Service(settings, replacement, store)
            app = App(settings, svc)
            srv = Server(("127.0.0.1", 0), make_handler(app))
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                for bad_id in ("job-missing", "job-trunc", "job-tamper", "job-null-id", "job-bad-hash", "job-empty-hash"):
                    req = urllib.request.Request(
                        f"{base}/v1/plans/{bad_id}/platform-answer",
                        method="POST",
                        data=json.dumps({"stage": "verify_complete_artifact", "policy_version": "p"}).encode(),
                        headers={"Content-Type": "application/json", "Authorization": "Bearer tok"},
                    )
                    with self.assertRaises(urllib.error.HTTPError) as cm:
                        urllib.request.urlopen(req, timeout=5)
                    self.assertEqual(cm.exception.code, 409, bad_id)

                # /v1/meta exposes registry_source, registry_file, and legacy_registry_hash
                req = urllib.request.Request(f"{base}/v1/meta", headers={"Authorization": "Bearer tok"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    meta = json.loads(resp.read())
                self.assertEqual(meta["settings"]["registry_source"], "file")
                self.assertEqual(meta["settings"]["registry_file"], str(FIXTURE))
                self.assertEqual(meta["settings"]["legacy_registry_hash"], original.content_hash)
            finally:
                srv.shutdown()
                svc.pool.shutdown()

    def test_bounded_hash_validated_cache_skips_reread_vectors_and_global_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            r1 = Registry(_mutated_rows("v1"), directory)
            r2 = Registry(_mutated_rows("v2"), directory)
            r3 = Registry(_mutated_rows("v3"), directory)
            current = Registry(_mutated_rows("current"), directory)
            for reg in (r1, r2, r3):
                reg.persist_snapshot()
            # Plant an unreadable/invalid vectors cache for r1 to prove historical answers NEVER load vectors
            (Path(directory) / f"vectors-{r1.content_hash[:16]}.json").write_text("{corrupt vectors", encoding="utf-8")

            first_eid = r1.raw_rows[0]["exercise_id"]
            store = MemoryStore()
            store.save(_make_done_platform_job("j1", [first_eid], registry_hash=r1.content_hash))
            store.save(_make_done_platform_job("j2", [first_eid], registry_hash=r2.content_hash))
            store.save(_make_done_platform_job("j3", [first_eid], registry_hash=r3.content_hash))

            settings = Settings(data_dir=directory, snapshot_cache_size=2)
            svc = Service(settings, current, store)
            try:
                load_calls: list[tuple[str, bool]] = []
                real_loader = service_mod._load_verified_snapshot_rows

                def spy_loader(path: Path, expected_hash: str):
                    load_calls.append((expected_hash, svc._lock.locked()))
                    return real_loader(path, expected_hash)

                with patch.object(service_mod, "_load_verified_snapshot_rows", side_effect=spy_loader), \
                        patch("uzcure_v4.platform.answer", return_value={}):
                    # Three answers for j1 -> read from disk ONLY ONCE, and NEVER under self._lock
                    for _ in range(3):
                        svc.platform_answer("j1", {"stage": "VERIFY", "policy_version": "p"})
                    self.assertEqual(load_calls, [(r1.content_hash, False)])

                    # Fill bounded LRU (capacity 2) with r2, then r3 -> evicts r1
                    svc.platform_answer("j2", {"stage": "VERIFY", "policy_version": "p"})
                    svc.platform_answer("j3", {"stage": "VERIFY", "policy_version": "p"})
                    self.assertEqual(len(svc._snapshot_cache), 2)

                    # Accessing r1 again after eviction reloads and re-validates from disk
                    svc.platform_answer("j1", {"stage": "VERIFY", "policy_version": "p"})
                    self.assertEqual([h for h, _ in load_calls],
                                     [r1.content_hash, r2.content_hash, r3.content_hash, r1.content_hash])
                    self.assertTrue(all(not held for _, held in load_calls))

                # Deleting a cached snapshot invalidates cache and returns Conflict
                (Path(directory) / f"registry-{r1.content_hash}.jsonl").unlink()
                with self.assertRaises(Conflict):
                    svc.platform_answer("j1", {"stage": "VERIFY", "policy_version": "p"})

                # Truncating a cached snapshot invalidates cache and returns Conflict
                p3 = Path(directory) / f"registry-{r3.content_hash}.jsonl"
                p3.write_text(p3.read_text(encoding="utf-8")[:20], encoding="utf-8")
                with self.assertRaises(Conflict):
                    svc.platform_answer("j3", {"stage": "VERIFY", "policy_version": "p"})
            finally:
                svc.pool.shutdown()

    def test_historical_snapshot_disk_load_does_not_stall_concurrent_load_or_submit(self):
        with tempfile.TemporaryDirectory() as directory:
            old_reg = Registry(_mutated_rows("old"), directory)
            old_reg.persist_snapshot()
            new_reg = Registry(_mutated_rows("new"), directory)
            first_eid = old_reg.raw_rows[0]["exercise_id"]
            store = MemoryStore()
            store.save(_make_done_platform_job("j-old", [first_eid], registry_hash=old_reg.content_hash))

            svc = Service(Settings(data_dir=directory), new_reg, store, runner=lambda *a, **k: None)
            svc.pool.shutdown()
            svc.pool = DeferredPool()

            entered = threading.Event()
            release = threading.Event()
            real_loader = service_mod._load_verified_snapshot_rows

            def slow_loader(path: Path, expected_hash: str):
                entered.set()
                release.wait(5)
                return real_loader(path, expected_hash)

            err: list[Exception] = []

            def run_answer():
                try:
                    svc.platform_answer("j-old", {"stage": "VERIFY", "policy_version": "p"})
                except Exception as exc:  # noqa: BLE001
                    err.append(exc)

            with patch.object(service_mod, "_load_verified_snapshot_rows", side_effect=slow_loader), \
                    patch("uzcure_v4.platform.answer", return_value={}):
                t = threading.Thread(target=run_answer)
                t.start()
                self.assertTrue(entered.wait(2), "slow snapshot load did not start")
                # While historical snapshot load is blocked on disk I/O, load() and submit() MUST NOT block
                status = svc.load()
                self.assertEqual(status["in_progress"], 0)
                job, cached = svc.submit({"case": "Synthetic concurrent case while historical answer loads."})
                self.assertFalse(cached)
                self.assertEqual(job["registry_hash"], new_reg.content_hash)
                release.set()
                t.join(timeout=5)
            self.assertEqual(err, [])

    def test_corrupt_existing_snapshot_repaired_and_failed_reload_keeps_old_registry(self):
        with tempfile.TemporaryDirectory() as directory:
            original = Registry(rows_from_file(FIXTURE), directory)
            original.persist_snapshot()
            snap_path = Path(directory) / f"registry-{original.content_hash}.jsonl"
            full_bytes = snap_path.read_text(encoding="utf-8")
            # Truncate existing snapshot on disk before boot
            snap_path.write_text(full_bytes[: len(full_bytes) // 2], encoding="utf-8")

            svc = Service(Settings(data_dir=directory), original, MemoryStore())
            try:
                # Boot must have detected truncation and repaired the snapshot file atomically
                self.assertEqual(snap_path.read_text(encoding="utf-8").strip(), full_bytes.strip())

                # Reloading onto a failing storage target must refuse the swap and keep original in service
                replacement = Registry(_mutated_rows("fail-persist"), directory)
                with patch.object(replacement, "persist_snapshot", side_effect=OSError("disk full")):
                    with self.assertRaises(OSError):
                        svc.reg = replacement
                self.assertIs(svc.reg, original)
            finally:
                svc.pool.shutdown()

    def test_boot_and_submit_survive_unwritable_snapshot_storage_without_500(self):
        with tempfile.TemporaryDirectory() as directory:
            original = Registry(rows_from_file(FIXTURE), directory)
            with patch.object(original, "persist_snapshot", side_effect=OSError("read-only filesystem")):
                svc = Service(Settings(data_dir=directory), original, MemoryStore(), runner=lambda *a, **k: None)
                svc.pool.shutdown()
                svc.pool = DeferredPool()
                job, cached = svc.submit({"case": "Synthetic submission when snapshot disk is read-only."})
                self.assertFalse(cached)
                self.assertEqual(job["registry_hash"], original.content_hash)

    def test_env_file_utf8_and_settings_public(self):
        with tempfile.TemporaryDirectory() as directory:
            env_path = Path(directory) / "v4.env"
            expected_hash = "a" * 64
            env_path.write_text(
                f"# Комментарий UTF-8\nV4_LEGACY_REGISTRY_HASH={expected_hash.upper()}\nV4_REGISTRY_FILE=/registry/exercises.jsonl\n",
                encoding="utf-8",
            )
            saved = {k: os.environ.get(k) for k in ("V4_ENV_FILE", "V4_LEGACY_REGISTRY_HASH", "V4_REGISTRY_FILE")}
            try:
                for k in saved:
                    os.environ.pop(k, None)
                os.environ["V4_ENV_FILE"] = str(env_path)
                # Exercise _env_file() directly with UTF-8 content
                from uzcure_v4 import config as cfg_mod
                parsed = cfg_mod._env_file()
                self.assertEqual(parsed["V4_LEGACY_REGISTRY_HASH"], expected_hash.upper())
                self.assertEqual(parsed["V4_REGISTRY_FILE"], "/registry/exercises.jsonl")
                s = Settings(registry_source="file", registry_file=parsed["V4_REGISTRY_FILE"],
                             legacy_registry_hash=parsed["V4_LEGACY_REGISTRY_HASH"].lower())
                pub = s.public()
                self.assertEqual(pub["registry_source"], "file")
                self.assertEqual(pub["registry_file"], "/registry/exercises.jsonl")
                self.assertEqual(pub["legacy_registry_hash"], expected_hash)
            finally:
                for k, v in saved.items():
                    os.environ.pop(k, None)
                    if v is not None:
                        os.environ[k] = v

    def test_corrupt_snapshot_is_not_used(self):
        with tempfile.TemporaryDirectory() as directory:
            rows = rows_from_file(FIXTURE)
            original = Registry(rows, directory)
            original.persist_snapshot()
            path = Path(directory) / f"registry-{original.content_hash}.jsonl"
            rows[0]["canonical_name"] += " corrupt"
            path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
            replacement = Registry(rows, directory)
            with self.assertRaisesRegex(RuntimeError, "does not match"):
                replacement.snapshot(original.content_hash)

    def test_duplicate_or_empty_registry_rejected(self):
        rows = rows_from_file(FIXTURE)
        for invalid in ([], rows + [rows[0]]):
            with self.assertRaises(ValueError):
                Registry(invalid)

    def test_source_mutation_does_not_modify_snapshot(self):
        rows = rows_from_file(FIXTURE)
        registry = Registry(rows)
        rows[0]["display_name"]["en"] = "mutated"
        self.assertNotEqual(registry.raw_rows[0]["display_name"].get("en"), "mutated")

    def test_real_platform_answer_uses_historical_snapshot_display_name_and_instructions(self):
        """End-to-end with real platform.answer (not mocked): historical _SnapshotView serves pre-reload text."""
        with tempfile.TemporaryDirectory() as directory:
            orig_rows = rows_from_file(FIXTURE)
            eid = orig_rows[0]["exercise_id"]
            orig_name = "Original Snapshot Exercise Name"
            orig_instr = "Original Snapshot Instructions"
            targets = {"ru": "Название упражнения", "uz": "Mashq nomi", "uz_cyrl": "Машқ номи"}
            orig_rows[0]["version"] = 1
            orig_rows[0]["display_name"] = {"en": orig_name, "ru": targets["ru"], "uz": targets["uz"],
                                           "uz-Latn": targets["uz"], "uz-Cyrl": targets["uz_cyrl"]}
            orig_rows[0]["instructions"] = {"en": orig_instr, "ru": orig_instr, "uz": orig_instr, "uz-Latn": orig_instr, "uz-Cyrl": orig_instr}
            original = Registry(orig_rows, directory)
            original.persist_snapshot()

            new_rows = rows_from_file(FIXTURE)
            new_rows[0]["version"] = 2
            new_rows[0]["display_name"] = {"en": "Replacement Name", "ru": "Replacement Name", "uz": "Replacement Name", "uz-Latn": "Replacement Name", "uz-Cyrl": "Replacement Name"}
            new_rows[0]["instructions"] = {"en": "Replacement Instr", "ru": "Replacement Instr", "uz": "Replacement Instr", "uz-Latn": "Replacement Instr", "uz-Cyrl": "Replacement Instr"}
            replacement = Registry(new_rows, directory)

            job = {
                "id": "real-platform-hist",
                "request_key": "rk-real-platform-hist",
                "contract": "platform",
                "status": "done",
                "registry_hash": original.content_hash,
                "assess": {
                    "summary_en": "55-year-old adult with knee osteoarthritis.",
                    "facts": [{"id": "F1", "text_en": "Knee osteoarthritis.", "source_quote": "knee osteoarthritis",
                               "kind": "diagnosis", "status": "present", "category": "diagnosis",
                               "temporality": "current", "laterality": "unknown", "field": "diagnosis"}],
                    "restrictions": [],
                    "medications": [],
                    "condition_codes": [],
                    "unmapped_conditions": ["knee osteoarthritis"],
                    "retrieval_needs": [{"id": "n1", "goal_en": "Strengthen knee", "search_query_en": "knee",
                                         "requested_by_doctor": False}],
                    "safety_domains": [],
                    "phased_progression": {"needed": False, "reason_en": "single phase"},
                    "acute_status": "stable",
                    "missing_information": [],
                    "field_classifications": [{"field": "diagnosis", "classification": "CLINICAL_REQUIRED"}],
                    "blocking_missing": [],
                    "contradictions": [],
                    "red_flag_details": [],
                },
                "plan": {
                    "phases": [
                        {
                            "from_day": 1,
                            "to_day": 14,
                            "progression": {"source_ids": ["F1"]},
                            "exercises": [
                                {
                                    "exercise_id": eid,
                                    "need_id": "n1",
                                    "sets": 3,
                                    "reps": 10,
                                    "duration_minutes": None,
                                    "days_per_week": 3,
                                    "sessions_per_day": 1,
                                    "side": "both",
                                    "hold_seconds": None,
                                }
                            ],
                        }
                    ],
                    "statements": [],
                    "doctor_questions": [],
                    "needs_disposition": [],
                    "uncovered_needs": [],
                    "safety_rules": [],
                    "reassessment": {"when_en": "2 weeks", "what_en": "pain", "source_ids": ["F1"]},
                },
                "offered_by_need": {"n1": [eid]},
                "verify": {"items": [{"ref": "ex0_0", "verdict": "OK", "reason_en": "matches snapshot"}], "missing_domains": []},
                "platform_texts": {},
                "registry_fidelity": {
                    f"reg:{eid}:v1:name": {
                        "key": f"reg:{eid}:v1:name",
                        "exercise_id": eid,
                        "version": 1,
                        "field": "name",
                        "en": orig_name,
                        "targets": targets,
                        "ru": True,
                        "uz": True,
                        "uz_cyrl": True,
                        "issue": None,
                    }
                },
            }
            store = MemoryStore()
            store.save(job)
            svc = Service(Settings(data_dir=directory), replacement, store)
            try:
                single_msg = "Answer.\n" + json.dumps({
                    "case": "[s1] 55-year-old adult with knee osteoarthritis.",
                    "source_ids": ["case_history"],
                    "target_language": "en",
                })
                single = svc.platform_answer(
                    "real-platform-hist",
                    {"stage": "author_complete_plan_single_request", "user_message": single_msg, "policy_version": "p1"},
                )
                ex_out = single["tool_input"]["author"]["plan"]["phases"][0]["exercises"][0]
                self.assertEqual(ex_out["name"]["en"], orig_name)
                self.assertEqual(ex_out["instructions"]["en"], orig_instr)

                verify = svc.platform_answer(
                    "real-platform-hist",
                    {
                        "stage": "verify_complete_artifact",
                        "policy_version": "p1",
                        "user_message": json.dumps({
                            "claims": [{"claim_path": "phases.0.exercises.0", "support": []}],
                            "shared_context": {
                                "presentation_texts": [
                                    {"id": "t_orig", "en": orig_name, **targets},
                                    {"id": "t_wrong_target", "en": orig_name, **targets, "ru": "other target"},
                                    {"id": "t_wrong_revision", "en": orig_name, **targets,
                                     "exercise_id": eid, "version": 2, "field": "name"},
                                    {"id": "t_repl", "en": "Replacement Name", "ru": "localized", "uz": "localized", "uz_cyrl": "localized"},
                                ]
                            },
                        }),
                    },
                )
                self.assertEqual(verify["tool_input"]["verdicts"][0]["claim_path"], "phases.0.exercises.0")
                fid_by_id = {r["id"]: r for r in verify["tool_input"]["presentation_fidelity"]}
                self.assertTrue(fid_by_id["t_orig"]["ru"])
                self.assertFalse(fid_by_id["t_repl"]["ru"])
                self.assertFalse(fid_by_id["t_wrong_target"]["ru"])
                self.assertFalse(fid_by_id["t_wrong_revision"]["ru"])
            finally:
                svc.pool.shutdown()
