"""Direct-PostgreSQL registry sync after the concurrent v1259 release: joint behaviour on a real database.

What is under test is the service as a whole (uzcure_v4.api.App over uzcure_v4.registry): what it loads, what it
serves, what it stamps as "already seen" and what it publishes, while another writer commits at an exact boundary.
See concurrent_harness.py for the database, the receipt table (backend-receipt-projection-contract.md) and the tap.

These tests were first run, unchanged, against the captured foreign release
(registry-repair-20261129/task/fable-concurrent-engine/foreign_pkg). That run is a local reproduction on a test
database of what the captured source does; it is not an observation of production.
"""
from __future__ import annotations

import json
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import concurrent_harness as H
from uzcure_v4 import core, engine
from uzcure_v4.registry import Registry
from uzcure_v4.service import BadRequest

needs_pg = unittest.skipUnless(H.PG_URL, "V4_TEST_PG_URL not set")
DIMENSIONS = getattr(core, "EMBEDDING_DIMENSIONS", 1536)


def unit_vectors(texts, deadline=None):
    return [[1.0] + [0.0] * (DIMENSIONS - 1) for _ in texts], {}


def short_vectors(texts, deadline=None):
    return [[1.0, 0.0] for _ in texts], {}


class PgCase(unittest.TestCase):
    def setUp(self):
        self.db = H.Database()
        self.addCleanup(self.db.close)
        tmp = H.temp_dir()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def fresh(self, **kwargs) -> H.Database:
        db = H.Database(**kwargs)
        self.addCleanup(db.close)
        return db

    def data_dir(self) -> Path:
        tmp = H.temp_dir()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    def registry_status(self, app) -> dict:
        return app.meta()["registry"]


@needs_pg
class RowsAndFingerprintComeFromOneSnapshot(PgCase):
    """The state the service remembers as "seen" must be the state of the rows it holds."""

    def test_a_commit_at_any_boundary_of_the_boot_read_is_served_after_the_next_check(self):
        points = [("closed", 1)] + [("statement", k) for k in range(1, 9)]
        fired = 0
        for point in points:
            with self.subTest(point=point):
                db, data = self.fresh(), self.data_dir()
                db.seed(3)
                with H.tapped(db) as tap:
                    tap.hook = H.once(*point, lambda: db.edit("EX_001", canonical_name="Committed at the boundary"))
                    app = H.boot(db, data)
                    hook, tap.hook = tap.hook, None
                    if not hook.fired:      # this build makes fewer round trips than `point`
                        continue
                    fired += 1
                    H.sync(app)
                self.assertEqual(H.served(app), H.in_database(db),
                                 f"after one sync check the service still answers from rows older than the database "
                                 f"(writer committed at {point})")
        self.assertGreaterEqual(fired, 2)

    def test_every_reported_reload_is_a_real_change_and_a_no_op_means_current(self):
        """A writer commits again while a check is in flight (after each of its round trips in turn)."""
        fired = 0
        for offset, event in [(1, "closed"), *[(k, "statement") for k in range(1, 9)]]:
            with self.subTest(event=event, offset=offset):
                db, data = self.fresh(), self.data_dir()
                db.seed(3)
                with H.tapped(db) as tap:
                    app = H.boot(db, data)
                    db.edit("EX_001", canonical_name="First change")
                    n = (tap.closed if event == "closed" else tap.statements) + offset
                    tap.hook = H.once(event, n, lambda: db.edit("EX_002", canonical_name="Second change"))
                    checks = []
                    for _ in range(5):      # the writer lands during the first or second check at the latest
                        before = app.svc.reg.content_hash
                        result = H.sync(app)
                        checks.append((result["reloaded"], app.svc.reg.content_hash != before))
                    hook, tap.hook = tap.hook, None
                    if not hook.fired:
                        continue
                    fired += 1
                for reported, changed in checks:
                    self.assertEqual(reported, changed, f"reloaded flag does not describe what happened: {checks}")
                self.assertEqual(H.served(app), H.in_database(db))
                self.assertFalse(checks[-1][0], f"the service never settles on the committed state: {checks}")
        self.assertGreaterEqual(fired, 2)

    def test_boot_reads_inside_one_repeatable_read_read_only_transaction(self):
        self.db.seed(2)
        with H.tapped(self.db) as tap:
            H.boot(self.db, self.dir)
        self.assertEqual(tap.closed, 1, "boot opened more than one database session to read one catalog state")
        self.assertRegex(tap.sql[0].upper(), r"REPEATABLE READ.*READ ONLY")
        # the engine role holds SELECT only; nothing but reads may be sent
        self.assertFalse([s for s in tap.sql[1:] if not s.lstrip().upper().startswith("SELECT")])


@needs_pg
class ReceiptProjection(PgCase):
    """Receipts come from the backend-owned table, joined on (exercise_id, row_id, registry_version)."""

    def boot(self, **over):
        return H.boot(self.db, self.dir, **over)

    def test_acceptance_and_withdrawal_without_a_version_change_reach_the_service_on_the_next_check(self):
        self.db.seed(3)
        app = self.boot()
        self.assertNotIn("dose_review", app.svc.reg.by_id["EX_002"])
        version = self.db.identity("EX_002")[1]

        envelope = self.db.accept("EX_002")
        self.assertEqual(self.db.identity("EX_002")[1], version)      # no column moved: only the receipt table did
        self.assertTrue(H.sync(app)["reloaded"], "an acceptance did not change what the service saw")
        row = app.svc.reg.by_id["EX_002"]
        self.assertEqual(row["dose_review"], envelope)
        self.assertTrue(engine.has_current_dose_review(row))
        self.assertEqual(engine.dose_bounds(row)["registry_dose_source"]["status"], "receipt_bound")
        self.assertNotIn("dose_review", app.svc.reg.by_id["EX_001"])
        receipts = self.registry_status(app)["receipts"]
        self.assertEqual((receipts["source"], receipts["valid"], receipts["rejected"], receipts["stale"]),
                         ("postgres_receipt_projection", 1, 0, 0))
        self.assertFalse(H.sync(app)["reloaded"])

        self.db.withdraw("EX_002")
        self.assertEqual(self.db.identity("EX_002")[1], version)
        self.assertTrue(H.sync(app)["reloaded"], "a withdrawal did not change what the service saw")
        row = app.svc.reg.by_id["EX_002"]
        self.assertNotIn("dose_review", row)
        self.assertEqual(engine.dose_bounds(row)["registry_dose_source"]["status"], "recorded_source")
        self.assertEqual(self.registry_status(app)["receipts"]["valid"], 0)

    def test_a_row_edited_after_its_acceptance_is_served_without_the_receipt_and_counted_stale(self):
        self.db.seed(2)
        self.db.accept("EX_001")
        app = self.boot()
        self.assertTrue(engine.has_current_dose_review(app.svc.reg.by_id["EX_001"]))
        self.db.edit("EX_001", default_reps="20")
        self.assertTrue(H.sync(app)["reloaded"])
        row = app.svc.reg.by_id["EX_001"]
        self.assertEqual(row["default_reps"], "20")
        self.assertNotIn("dose_review", row)
        receipts = self.registry_status(app)["receipts"]
        self.assertEqual((receipts["valid"], receipts["stale"]), (0, 1))

    def test_a_dose_changed_under_an_unchanged_version_is_rejected_by_the_digest(self):
        """A writer that bypasses the version trigger: the join still matches, the receipt must not count."""
        self.db.seed(2)
        self.db.accept("EX_001")
        app = self.boot()
        self.db.raw_update("UPDATE exercise_library SET default_reps = '99' WHERE exercise_id = 'EX_001'")
        app.reload_registry()
        row = app.svc.reg.by_id["EX_001"]
        self.assertEqual(row["default_reps"], "99")
        self.assertFalse(engine.has_current_dose_review(row))
        self.assertNotEqual(engine.dose_bounds(row).get("registry_dose_source", {}).get("status"), "receipt_bound")
        receipts = self.registry_status(app)["receipts"]
        self.assertEqual((receipts["valid"], receipts["rejected"]), (0, 1))

    def test_an_envelope_that_disagrees_with_its_own_table_row_is_never_served_as_a_receipt(self):
        self.db.seed(4)
        good = self.db.envelope("EX_001")
        self.db.accept("EX_001", envelope={**good, "audit_id": 9999})
        self.db.raw_update("UPDATE exercise_registry_dose_receipts SET audit_id = 7001 WHERE exercise_id = 'EX_001'")
        self.db.accept("EX_002", envelope={**self.db.envelope("EX_002"), "review_id": "web:other"},
                       review_id="web:fixture-review")
        self.db.accept("EX_003", envelope={**self.db.envelope("EX_003"), "registry_version": 5}, registry_version=1)
        self.db.accept("EX_004", envelope={k: v for k, v in self.db.envelope("EX_004").items() if k != "review_id"},
                       review_id="web:fixture-review")
        app = self.boot()
        for exercise_id in ("EX_001", "EX_002", "EX_003", "EX_004"):
            with self.subTest(exercise_id=exercise_id):
                row = app.svc.reg.by_id[exercise_id]
                self.assertFalse(engine.has_current_dose_review(row))
                self.assertNotEqual(engine.dose_bounds(row).get("registry_dose_source", {}).get("status"), "receipt_bound")
        receipts = self.registry_status(app)["receipts"]
        self.assertEqual(receipts["valid"], 0)
        self.assertEqual(receipts["inconsistent"] + receipts["rejected"], 4)

    def test_auto_approved_is_not_a_dose_review_and_a_placeholder_stays_withheld(self):
        shape = next(iter(engine.PLACEHOLDER_RANGES.values()))
        self.db.insert(H.fixture_row(1, governance_tier="AUTO_APPROVED", dosage_ranges=shape,
                                     evidence_provenance={"governance_tier": "AUTO_APPROVED",
                                                          "clinical_reviewer": "guideline_auto_approved_v1259"}))
        self.db.insert(H.fixture_row(2, governance_tier="AUTO_APPROVED"))
        self.db.insert(H.fixture_row(3, governance_tier="AUTO_APPROVED", dosage_ranges=shape))
        self.db.accept("EX_003")
        app = self.boot()
        placeholder, plain, reviewed = (app.svc.reg.by_id[f"EX_00{n}"] for n in (1, 2, 3))
        self.assertEqual(placeholder["governance_tier"], "AUTO_APPROVED")
        self.assertFalse(engine.has_current_dose_review(placeholder))
        self.assertTrue(engine.is_placeholder_dose(placeholder))
        self.assertFalse(engine.has_registry_dose(placeholder))
        self.assertNotIn("sets", engine.dose_bounds(placeholder))
        self.assertFalse(engine.has_current_dose_review(plain))
        self.assertEqual(engine.dose_bounds(plain)["registry_dose_source"]["status"], "recorded_source")
        # only a recorded acceptance lifts the placeholder rule, and only for its own row
        self.assertTrue(engine.has_current_dose_review(reviewed))
        self.assertFalse(engine.is_placeholder_dose(reviewed))
        self.assertEqual(self.registry_status(app)["receipts"]["valid"], 1)

    def test_all_38_columns_reach_the_row_and_nothing_else_does(self):
        source = H.fixture_row(1, evidence_pmids=["12345678"], icf_codes=["b730", "d450"],
                               clinical_profile={"safety": {"stop_criteria": ["fixture stop"], "red_flags": ["fixture flag"]}},
                               evidence_provenance={"verified_sources": [{"pmid": "12345678", "title": "Fixture title"}]})
        self.db.insert(source)
        app = self.boot()
        raw = app.svc.reg.raw_rows[0]
        self.assertEqual(set(raw), set(H.EXPORTED_COLUMNS))
        for column in ("clinical_profile", "evidence_provenance", "evidence_pmids", "icf_codes", "governance_tier",
                       "body_system", "video_status", "difficulty_rank", "progression_criteria"):
            self.assertEqual(raw[column], source[column], column)
        self.assertEqual(raw["version"], 1)


@needs_pg
class Admission(PgCase):
    def test_only_active_rows_with_a_recorded_approval_are_served(self):
        self.db.insert(H.fixture_row(1))
        self.db.insert(H.fixture_row(2), approval_status=None)
        self.db.insert(H.fixture_row(3), approval_status="pending_review")
        self.db.insert(H.fixture_row(4), is_active=False)
        self.db.insert(H.fixture_row(5), is_active=None)
        app = H.boot(self.db, self.dir)
        self.assertEqual(sorted(H.served(app)), ["EX_001"])

    def legacy_database(self) -> H.Database:
        ddl = ("CREATE TABLE exercise_library (" + ", ".join(f"{c} TEXT" for c in H.LEGACY_COLUMNS)
               + ", is_active BOOLEAN, approval_status TEXT)")
        db = self.fresh(library_ddl=ddl, receipts=False)
        for exercise_id, approval in (("approved_row", "approved"), ("null_approval", None), ("draft", "pending_review")):
            db.admin.execute("INSERT INTO exercise_library (exercise_id, canonical_name, is_active, approval_status) "
                             "VALUES (%s, %s, TRUE, %s)", [exercise_id, exercise_id, approval])
        return db

    def test_a_pre_v1259_database_never_serves_a_row_without_a_recorded_approval(self):
        db = self.legacy_database()
        try:
            app = H.boot(db, self.dir)
        except RuntimeError:
            return          # refusing the database is a correct answer; serving the row is not
        self.assertNotIn("null_approval", H.served(app))

    def test_explicit_legacy_mode_serves_a_database_proven_to_hold_no_authority_state(self):
        db = self.legacy_database()
        with self.assertRaisesRegex(RuntimeError, "exercise_registry_dose_receipts"):
            H.boot(db, self.dir)
        app = H.boot(db, self.data_dir(), registry_receipt_projection="legacy_verified_absent")
        self.assertEqual(sorted(H.served(app)), ["approved_row"])
        status = self.registry_status(app)
        self.assertEqual(status["receipts"]["source"], "legacy_verified_absent")
        self.assertEqual(app.meta()["settings"]["registry_receipt_capability"], "unreceipted_only")
        # the check keeps working there: a content change is seen, no change is a no-op
        self.assertFalse(H.sync(app)["reloaded"])
        db.admin.execute("UPDATE exercise_library SET canonical_name = 'renamed' WHERE exercise_id = 'approved_row'")
        self.assertTrue(H.sync(app)["reloaded"])
        self.assertEqual(H.served(app), {"approved_row": "renamed"})
        # ... and it stops being accepted the moment an acceptance exists that this loader could not carry
        db.admin.execute("CREATE TABLE audit_logs (resource_type TEXT, event_type TEXT, success TEXT)")
        self.assertFalse(H.sync(app)["reloaded"])
        db.admin.execute("INSERT INTO audit_logs VALUES ('exercise_library', 'registry.metadata.accept', 'true')")
        with self.assertRaisesRegex(RuntimeError, "receipt"):
            H.sync(app)
        self.assertEqual(H.served(app), {"approved_row": "renamed"})


@needs_pg
class MissingOrUnreadableProjection(PgCase):
    def test_boot_refuses_a_database_without_the_receipt_table(self):
        db = self.fresh(receipts=False)
        db.seed(2)
        with self.assertRaisesRegex(RuntimeError, "exercise_registry_dose_receipts"):
            H.boot(db, self.dir)

    def test_losing_the_table_while_running_keeps_the_last_good_registry_and_says_so(self):
        self.db.seed(2)
        self.db.accept("EX_001")
        app = H.boot(self.db, self.dir)
        before = H.served(app)
        self.db.admin.execute("ALTER TABLE exercise_registry_dose_receipts RENAME TO receipts_moved_away")
        self.db.edit("EX_002", canonical_name="Edited while the projection is missing")
        with self.assertRaisesRegex(RuntimeError, "exercise_registry_dose_receipts"):
            H.sync(app)
        self.assertEqual(H.served(app), before)
        status = self.registry_status(app)
        self.assertIn("exercise_registry_dose_receipts", status["last_sync_error"])
        self.assertEqual(status["receipts"]["valid"], 1)               # still describes the rows being served
        self.assertTrue(engine.has_current_dose_review(app.svc.reg.by_id["EX_001"]))
        self.db.admin.execute("ALTER TABLE receipts_moved_away RENAME TO exercise_registry_dose_receipts")
        self.assertTrue(H.sync(app)["reloaded"])
        self.assertEqual(H.served(app), H.in_database(self.db))
        self.assertNotIn("last_sync_error", self.registry_status(app))

    def test_read_only_role_needs_the_table_grant_and_never_the_audit_log(self):
        self.db.seed(2)
        envelope = self.db.accept("EX_001")
        self.db.admin.execute("CREATE TABLE audit_logs (resource_type TEXT, event_type TEXT, success TEXT)")
        self.db.admin.execute("INSERT INTO audit_logs VALUES ('exercise_library', 'registry.metadata.accept', 'true')")

        ungranted = self.db.readonly_role(receipts=False)
        with self.assertRaisesRegex(RuntimeError, "exercise_registry_dose_receipts"):
            H.boot(ungranted, self.dir)

        granted = self.db.readonly_role(receipts=True)
        with self.db._connect(granted) as probe:                     # the role really cannot read the audit log
            with self.assertRaises(Exception) as denied:
                probe.execute("SELECT 1 FROM audit_logs")
            self.assertIn("permission denied", str(denied.exception))
        app = H.boot(granted, self.data_dir())
        self.assertEqual(app.svc.reg.by_id["EX_001"]["dose_review"], envelope)
        self.assertEqual(app.meta()["settings"]["registry_receipt_capability"], "postgres_receipt_projection")
        self.assertFalse(H.sync(app)["reloaded"])

    def test_legacy_mode_cannot_be_used_to_skip_an_audit_log_it_cannot_read(self):
        db = self.fresh(receipts=False)
        db.seed(1)
        db.admin.execute("CREATE TABLE audit_logs (resource_type TEXT, event_type TEXT, success TEXT)")
        role = db.readonly_role(receipts=False)
        with self.assertRaisesRegex(RuntimeError, "receipt"):
            H.boot(role, self.dir, registry_receipt_projection="legacy_verified_absent")


@needs_pg
class OnlyVerifiedSnapshotsArePublished(PgCase):
    def latest(self) -> Path:
        return self.dir / "published" / "latest.jsonl"

    def published_names(self) -> dict | None:
        if not self.latest().exists():
            return None
        with self.latest().open(encoding="utf-8") as source:
            return {r["exercise_id"]: r["canonical_name"] for r in map(json.loads, filter(str.strip, source))}

    def test_a_catalog_with_no_offerable_row_is_refused_and_nothing_published_is_overwritten(self):
        self.db.seed(3)
        app = H.boot(self.db, self.dir, registry_snapshot_file=str(self.latest()))
        good = H.served(app)
        self.assertEqual(self.published_names(), good)
        good_hash = app.svc.reg.content_hash
        self.db.raw_update("UPDATE exercise_library SET is_active = FALSE, version = version + 1, updated_at = clock_timestamp()")
        with self.assertRaises(Exception):
            H.sync(app)
        self.assertEqual(H.served(app), good)
        self.assertEqual(self.published_names(), good, "the published snapshot was replaced by a refused catalog")
        self.assertTrue((self.dir / f"registry-{good_hash}.jsonl").exists())
        self.assertTrue(self.registry_status(app)["last_sync_error"])
        self.assertEqual(self.registry_status(app)["rows"], 3)
        self.db.raw_update("UPDATE exercise_library SET is_active = TRUE, version = version + 1, updated_at = clock_timestamp()")
        self.assertTrue(H.sync(app)["reloaded"])
        self.assertNotIn("last_sync_error", self.registry_status(app))

    def test_boot_refuses_a_catalog_with_no_offerable_row(self):
        self.db.insert(H.fixture_row(1), approval_status="pending_review")
        with self.assertRaises(Exception):
            H.boot(self.db, self.dir, registry_snapshot_file=str(self.latest()))
        self.assertIsNone(self.published_names())

    def test_a_reload_whose_vectors_fail_validation_changes_neither_service_nor_published_files(self):
        self.db.seed(3)
        with patch.object(core, "embed", unit_vectors):
            app = H.boot(self.db, self.dir, registry_snapshot_file=str(self.latest()), openai_api_key="test-key")
        good, good_hash = H.served(app), app.svc.reg.content_hash
        self.assertTrue(app.health()["ready"])
        self.assertEqual(self.published_names(), good)
        self.db.edit("EX_001", canonical_name="Edited, but its vectors will be invalid")
        with patch.object(core, "embed", short_vectors):
            with self.assertRaises(Exception):
                H.sync(app)
        self.assertEqual(H.served(app), good)
        self.assertTrue(app.health()["ready"])
        self.assertEqual(self.published_names(), good, "a snapshot was published before its vectors were validated")
        self.assertEqual(sorted(p.name for p in self.dir.glob("registry-*.jsonl")), [f"registry-{good_hash}.jsonl"])
        with patch.object(core, "embed", unit_vectors):
            self.assertTrue(H.sync(app)["reloaded"])
        self.assertEqual(self.published_names(), H.in_database(self.db))
        self.assertEqual(len(list(self.dir.glob("registry-*.jsonl"))), 2)      # the earlier version is kept

    def test_a_registry_started_without_vectors_is_published_only_once_they_are_valid(self):
        self.db.seed(2)

        def provider_down(texts, deadline=None):
            raise core.ProviderError("PROVIDER_UNAVAILABLE", "fixture: provider down", True)
        with patch.object(core, "embed", provider_down):
            app = H.boot(self.db, self.dir, registry_snapshot_file=str(self.latest()), openai_api_key="test-key")
        self.assertFalse(app.health()["ready"])
        self.assertIsNone(self.published_names())
        with patch.object(core, "embed", unit_vectors):
            app.svc.reg.ensure_vectors()            # what the next job does
        H.sync(app)
        self.assertEqual(self.published_names(), H.served(app))

    def test_duplicate_ids_in_a_file_source_are_refused_at_boot_and_on_reload(self):
        source = self.dir / "registry.jsonl"

        def write(rows):
            source.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        write([H.fixture_row(1), H.fixture_row(2)])
        app = H.boot("", self.dir, registry_source="file", registry_file=str(source),
                     registry_snapshot_file=str(self.latest()))
        good = H.served(app)
        write([H.fixture_row(1), H.fixture_row(1, canonical_name="Second row with the same id")])
        with self.assertRaises(Exception):
            app.reload_registry()
        self.assertEqual(H.served(app), good)
        self.assertTrue(self.registry_status(app)["last_sync_error"])
        with self.assertRaises(Exception):
            H.boot("", self.data_dir(), registry_source="file", registry_file=str(source))


@needs_pg
class Watcher(PgCase):
    def wait_for(self, condition, seconds=20.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.05)
        return False

    def test_watcher_picks_up_rows_and_receipts_survives_a_failed_check_and_stops(self):
        self.db.seed(2)
        app = H.boot(self.db, self.dir, registry_sync_interval_s=1)
        thread = app.start_registry_sync_watcher()
        self.addCleanup(app.stop_registry_sync_watcher)
        self.assertIsNotNone(thread)
        self.db.edit("EX_001", canonical_name="Seen by the watcher")
        self.assertTrue(self.wait_for(lambda: H.served(app) == H.in_database(self.db)))
        self.db.accept("EX_002")
        self.assertTrue(self.wait_for(lambda: "dose_review" in app.svc.reg.by_id["EX_002"]),
                        "the watcher never noticed an acceptance")
        # a check that fails leaves the registry in place and the watcher alive
        self.db.raw_update("UPDATE exercise_library SET is_active = FALSE, version = version + 1, updated_at = clock_timestamp()")
        self.assertTrue(self.wait_for(lambda: self.registry_status(app).get("last_sync_error")))
        self.assertEqual(len(H.served(app)), 2)
        self.assertTrue(thread.is_alive())
        self.db.raw_update("UPDATE exercise_library SET is_active = TRUE, canonical_name = canonical_name || ' again', "
                           "version = version + 1, updated_at = clock_timestamp()")
        self.assertTrue(self.wait_for(lambda: H.served(app) == H.in_database(self.db)))
        self.assertTrue(self.wait_for(lambda: not self.registry_status(app).get("last_sync_error")))
        app.stop_registry_sync_watcher()
        thread.join(10)
        self.assertFalse(thread.is_alive(), "the watcher did not stop")
        held = H.served(app)
        self.db.edit("EX_001", canonical_name="After the watcher stopped")
        time.sleep(1.5)
        self.assertEqual(H.served(app), held)
        self.assertTrue(H.sync(app)["reloaded"])       # the service itself still works without the watcher

    def test_watcher_is_off_for_a_file_source_and_for_interval_zero(self):
        self.db.seed(1)
        self.assertIsNone(H.boot(self.db, self.dir, registry_sync_interval_s=0).start_registry_sync_watcher())
        source = self.dir / "registry.jsonl"
        source.write_text(json.dumps(H.fixture_row(1)) + "\n", encoding="utf-8")
        app = H.boot("", self.data_dir(), registry_source="file", registry_file=str(source), registry_sync_interval_s=1)
        self.assertIsNone(app.start_registry_sync_watcher())

    def test_a_second_reload_during_one_in_flight_is_refused_and_nothing_is_half_swapped(self):
        self.db.seed(2)
        entered, release, outcome = threading.Event(), threading.Event(), {}
        with H.tapped(self.db) as tap:
            app = H.boot(self.db, self.dir)
            before = H.served(app)
            self.db.edit("EX_001", canonical_name="Loaded by the slow reload")

            def block(event, n):
                if event == "statement" and not entered.is_set():
                    entered.set()
                    release.wait(30)
            tap.hook = block

            def slow():
                try:
                    outcome["result"] = app.reload_registry()
                except Exception as error:  # noqa: BLE001
                    outcome["error"] = error
            worker = threading.Thread(target=slow)
            worker.start()
            self.assertTrue(entered.wait(30))
            for call in (app.reload_registry, lambda: H.sync(app)):
                with self.assertRaisesRegex(BadRequest, "already running"):
                    call()
            self.assertEqual(H.served(app), before)        # readers keep the complete previous registry meanwhile
            self.assertTrue(app.health()["ok"])
            release.set()
            worker.join(30)
            tap.hook = None
        self.assertNotIn("error", outcome)
        self.assertEqual(H.served(app), H.in_database(self.db))
        self.assertFalse(H.sync(app)["reloaded"])


@needs_pg
class EarlierRegistryVersionsStayReplayable(PgCase):
    def test_the_registry_a_job_started_on_is_still_exact_after_later_syncs(self):
        self.db.seed(3)
        first_envelope = self.db.accept("EX_001")
        app = H.boot(self.db, self.dir, registry_snapshot_file=str(self.dir / "latest.jsonl"))
        job_hash, job_rows = app.svc.reg.content_hash, json.loads(json.dumps(app.svc.reg.raw_rows))
        self.db.withdraw("EX_001")
        self.assertTrue(H.sync(app)["reloaded"])
        self.db.edit("EX_002", canonical_name="Renamed after the job started", instructions={"en": "New text."})
        self.db.raw_update("UPDATE exercise_library SET is_active = FALSE, version = version + 1, "
                           "updated_at = clock_timestamp() WHERE exercise_id = 'EX_003'")
        self.assertTrue(H.sync(app)["reloaded"])
        self.assertNotEqual(app.svc.reg.content_hash, job_hash)
        self.assertEqual(sorted(H.served(app)), ["EX_001", "EX_002"])

        old = app.svc.reg.snapshot(job_hash)
        self.assertEqual(old.content_hash, job_hash)
        self.assertEqual(old.raw_rows, job_rows)
        self.assertEqual(old.by_id["EX_001"]["dose_review"], first_envelope)     # as it was when the job ran
        self.assertTrue(engine.has_current_dose_review(old.by_id["EX_001"]))
        self.assertEqual(old.by_id["EX_002"]["canonical_name"], "Fixture exercise 2")
        self.assertIn("EX_003", old.by_id)
        self.assertEqual(len(list(self.dir.glob("registry-*.jsonl"))), 3)
        # a restart on the current database can still open the earlier version
        again = H.boot(self.db, self.dir)
        self.assertEqual(again.svc.reg.snapshot(job_hash).raw_rows, job_rows)
        self.assertIsInstance(old, Registry)


if __name__ == "__main__":
    unittest.main()
