"""Medicine rows as the doctor sees them on the platform (final sealed PMC measurement 2026-11-22).

f03: carbimazole twice and levothyroxine 50 mcg ('unclear') beside the current 88 mcg; 'unclear' medicines looked
current because the 'unclear' review item never reaches the platform. f04: '3 mL' arrived without 'intramuscular'.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_engine as T  # noqa: E402
from uzcure_v4 import engine as v4  # noqa: E402
from uzcure_v4 import medication as MED  # noqa: E402

try:
    import test_platform_contract as C  # noqa: E402
except Exception:  # noqa: BLE001
    C = None


def med(mid, name, status, quote, dose=None):
    return {**T.MED_BASE, "id": mid, "name_as_written": name, "name_generic_en": name, "status_in_case": status,
            "source_quote": quote, "dose_text_en": dose}


class Supersession(unittest.TestCase):
    def test_f03_shape(self):
        meds = [med("M1", "carbimazole", "unclear", "Neo-mercazole (10 mg three times per day)", "10 mg"),
                med("M2", "levothyroxine", "unclear", "started taking Synthroid (50 mcg)", "50 mcg"),
                med("M3", "carbimazole", "unclear", "advised to continue carbimazole (10 mg three times per day)", "10 mg"),
                med("M4", "levothyroxine", "current", "continued on Eltroxin 88mcg", "88mcg"),
                med("M5", "gabapentin", "unclear", "gabapentin")]
        rows, review = MED.build_schedule(meds)
        self.assertEqual([r["source"]["fact_id"] for r in rows], ["M3", "M4", "M5"])
        sup = {r["ref"]: r["text"] for r in review if r["kind"] == "medication_superseded"}
        self.assertEqual(set(sup), {"M1", "M2"})
        self.assertIn("M4", sup["M2"])

    def test_two_current_mentions_both_kept(self):  # a split dose is legitimate
        meds = [med("M1", "levothyroxine", "current", "levothyroxine 50 mcg morning", "50 mcg"),
                med("M2", "levothyroxine", "current", "levothyroxine 25 mcg evening", "25 mcg")]
        self.assertEqual(len(MED.build_schedule(meds)[0]), 2)

    def test_stopped_is_never_the_kept_one(self):
        meds = [med("M1", "warfarin", "unclear", "warfarin"), med("M2", "warfarin", "stopped", "warfarin was stopped")]
        rows, _ = MED.build_schedule(meds)
        self.assertEqual([r["source"]["fact_id"] for r in rows], ["M1"])


class RouteTable(unittest.TestCase):
    def test_route_tables_cover_every_route(self):
        for r in MED.ROUTES:
            if r != "other":
                self.assertIn(r, v4.ROUTE_EN, r)


@unittest.skipIf(C is None or C.Draft202012Validator is None, "jsonschema not installed")
class PlatformRows(unittest.TestCase):
    def test_route_travels_with_the_dose_and_unclear_asks_the_doctor(self):
        class Fake(C.EdgeFake):
            def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
                out = super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
                if name == "assess":
                    base = out["medications"][0]
                    base.update(route="intramuscular", form="injection")
                    out["medications"].append({**base, "name_as_written": "gabapentin", "name_generic_en": "gabapentin",
                                               "status_in_case": "unclear", "route": "intravenous", "form": None,
                                               "dose_text_en": None, "dose_value": None})
                return out
        job = C.run_platform(Fake())
        ans = C.single_request(job)
        self.assertEqual(C.schema_errors(ans), [])
        rows = ans["author"]["plan"]["medication_schedule"]
        en = lambda v: v["en"] if isinstance(v, dict) else v  # noqa: E731
        first = next(r for r in rows if "warfarin" in str(r["medication"]))
        self.assertIn("intramuscular injection", en(first["dose"]))
        unclear = next(r for r in rows if "gabapentin" in str(r["medication"]))
        self.assertIn("confirm before approving", en(unclear["instructions"]))
        self.assertEqual(en(unclear["dose"]), "")  # no dose: nothing (not a route) in the dose field
        self.assertNotIn("confirm before approving", en(first["instructions"]))
        self.assertIn("intravenous", en(unclear["instructions"]))  # the route moved to the instructions


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(C is None or C.Draft202012Validator is None, "jsonschema not installed")
class AlertOrder(unittest.TestCase):
    """Preview tests 2026-11-22: patient-specific precautions must come before general-evidence statements."""
    def test_patient_fact_precautions_first(self):
        class Fake(C.EdgeFake):
            def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
                out = super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
                if name == "author":
                    out["statements"].insert(0, {"text": "Studies support supervised exercise in general.", "kind": "precaution",
                                                 "channel": "GENERAL_EVIDENCE", "source_ids": [], "title": "General evidence"})
                return out
        job = C.run_platform(Fake())
        ans = C.single_request(job)
        self.assertEqual(C.schema_errors(ans), [])
        alerts = ans["author"]["plan"]["safety_alerts"]
        en = lambda v: v["en"] if isinstance(v, dict) else v  # noqa: E731
        texts = [en(a["detail"]) for a in alerts]
        gen = [i for i, t in enumerate(texts) if "Studies support" in t]
        pat = [i for i, t in enumerate(texts) if "Studies support" not in t]
        if gen and pat:
            self.assertGreater(min(gen), max(pat))
