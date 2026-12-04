"""Receipts written with the BACKEND's own code, read by the engine's direct-PostgreSQL loader.

Needs both V4_TEST_PG_URL and UZCURE_BACKEND_UNDER_TEST (the backend checkout, e.g. registry-repair-20261129/
backend-fix). The envelope is built by app.services.registry_dose_review_export.build_dose_review_export over the
five captured live rows (fixtures/registry_v1259_sample.jsonl) as PostgreSQL stores them; nothing of it is
re-implemented here. The backend module is imported, never edited, and no backend database code runs.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

import concurrent_harness as H
from uzcure_v4 import engine
from uzcure_v4.registry import rows_from_file

BACKEND = os.environ.get("UZCURE_BACKEND_UNDER_TEST")
SAMPLE = H.FIXTURES / "registry_v1259_sample.jsonl"


def backend_export():
    if str(Path(BACKEND)) not in sys.path:
        sys.path.insert(0, str(Path(BACKEND)))
    from app.services import registry_dose_review_export
    return registry_dose_review_export


@unittest.skipUnless(H.PG_URL and BACKEND, "V4_TEST_PG_URL and UZCURE_BACKEND_UNDER_TEST not both set")
class BackendBuiltReceiptsOnLiveSampleRows(unittest.TestCase):
    def setUp(self):
        self.db = H.Database()
        self.addCleanup(self.db.close)
        tmp = H.temp_dir()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.sample = rows_from_file(str(SAMPLE))
        for row in self.sample:
            self.db.insert(row, version=row["version"])
        self.export = backend_export()

    def project(self, exercise_id: str, audit_id: int) -> dict:
        row_id, version = self.db.identity(exercise_id)
        receipt = {"audit_id": audit_id, "row_id": row_id, "review_id": f"web:{exercise_id}",
                   "source_contract": self.export.SOURCE_CONTRACT}
        envelope = self.export.build_dose_review_export(self.db.stored_row(exercise_id), receipt, registry_version=version)
        self.db.accept(exercise_id, envelope=envelope)
        return envelope

    def test_every_backend_envelope_is_accepted_and_every_unreceipted_row_stays_unreceipted(self):
        reviewed = [r["exercise_id"] for r in self.sample][::2]
        envelopes = {eid: self.project(eid, 5000 + n) for n, eid in enumerate(reviewed)}
        app = H.boot(self.db, self.dir)
        self.assertEqual(len(app.svc.reg.rows), len(self.sample))
        for row in app.svc.reg.rows:
            with self.subTest(exercise_id=row["exercise_id"]):
                if row["exercise_id"] in envelopes:
                    self.assertEqual(row["dose_review"], envelopes[row["exercise_id"]])
                    self.assertTrue(engine.has_current_dose_review(row))
                    self.assertTrue(self.export.validate_exported_dose_review(row))     # the backend agrees
                    self.assertFalse(engine.is_placeholder_dose(row))
                    if "registry_dose_source" in engine.dose_bounds(row):
                        self.assertEqual(engine.dose_bounds(row)["registry_dose_source"]["status"], "receipt_bound")
                else:
                    self.assertNotIn("dose_review", row)
                    self.assertFalse(engine.has_current_dose_review(row))
                    self.assertEqual(row["governance_tier"], "AUTO_APPROVED")          # and that changes nothing
        self.assertEqual(app.meta()["registry"]["receipts"],
                         {"source": "postgres_receipt_projection", "valid": len(reviewed), "rejected": 0,
                          "stale": 0, "inconsistent": 0})

    def test_backend_and_engine_digest_the_stored_dose_columns_identically(self):
        app = H.boot(self.db, self.dir)
        for row in app.svc.reg.raw_rows:
            with self.subTest(exercise_id=row["exercise_id"]):
                self.assertEqual(self.export.exported_dose_digest(row), engine._exported_dose_digest(row))
                self.assertEqual(self.export.exported_dose_digest(row), H.dose_digest(row))

    def test_the_stored_rows_are_the_captured_rows(self):
        """The loader returns what the live capture holds for these rows, value for value."""
        app = H.boot(self.db, self.dir)
        captured = {r["exercise_id"]: r for r in self.sample}
        for row in app.svc.reg.raw_rows:
            self.assertEqual(row, captured[row["exercise_id"]], row["exercise_id"])


if __name__ == "__main__":
    unittest.main()
