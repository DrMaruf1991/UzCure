"""Label drug-interaction pairs (DrMaruf's audit 2026-11-22: clobazam + omeprazole, apixaban + clopidogrel were not shown)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_engine as T  # noqa: E402
from uzcure_v4 import engine as E  # noqa: E402


def med(mid, name, status="current"):
    return {"id": mid, "name_generic_en": name, "status_in_case": status}


CLOBAZAM = {"interaction_text": "Strong and moderate inhibitors of CYP2C19 (e.g., omeprazole, fluconazole) may increase "
                                "exposure to N-desmethylclobazam. Dosage adjustment may be necessary.", "set_id": "s1",
            "version": "3", "url": "u", "effective_time": "2024"}


class Pairs(unittest.TestCase):
    def test_label_names_another_current_medicine(self):
        out = E.label_interactions([("clobazam", CLOBAZAM), ("omeprazole", {"interaction_text": ""})],
                                   [med("M1", "clobazam"), med("M2", "omeprazole"), med("M3", "baclofen")])
        self.assertEqual([p["medicines"] for p in out], [["M1", "M2"]])
        self.assertIn("omeprazole", out[0]["sentence"])

    def test_stopped_medicine_and_unnamed_are_not_paired(self):
        out = E.label_interactions([("clobazam", CLOBAZAM)], [med("M1", "clobazam"), med("M2", "omeprazole", "stopped")])
        self.assertEqual(out, [])

    def test_combination_name_parts_match(self):
        lab = {"interaction_text": "Concomitant use with valsartan or other ARBs increases potassium.", "set_id": "s"}
        out = E.label_interactions([("spironolactone", lab)], [med("M1", "spironolactone"), med("M2", "sacubitril/valsartan")])
        self.assertEqual([p["medicines"] for p in out], [["M1", "M2"]])

    def test_one_row_per_pair(self):
        a = {"interaction_text": "Use with omeprazole raises levels.", "set_id": "a"}
        b = {"interaction_text": "Clobazam exposure rises with omeprazole. Omeprazole and clobazam: monitor.", "set_id": "b"}
        out = E.label_interactions([("clobazam", a), ("omeprazole", b)], [med("M1", "clobazam"), med("M2", "omeprazole")])
        self.assertEqual(len(out), 1)


class CheckRule(unittest.TestCase):
    def setUp(self):
        self.h = T.CheckRules()

    def errors(self, issues):
        return self.h.errors(issues)

    def plan(self, c):
        return self.h.plan(c)

    def test_a_label_pair_without_a_consideration_is_an_error(self):
        c = self.h.ctx()
        c["assess"]["label_interactions"] = [{"medicines": ["M1", "M9"], "evidence_id": "E1"}]
        p = self.plan(c)
        self.assertTrue(any("label interaction M1+M9" in e for e in self.errors(E.check(p, c, T.REG)[0])))
        p["statements"].append({"text": "x", "kind": "medication_consideration", "channel": "GENERAL_EVIDENCE",
                                "source_ids": ["M1", "M9", "E1"]})
        self.assertFalse(any("label interaction" in e for e in self.errors(E.check(p, c, T.REG)[0])))


if __name__ == "__main__":
    unittest.main()
