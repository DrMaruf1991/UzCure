"""A9 (2026-11-24): a GENERAL_EVIDENCE statement cites at least one evidence id and may cite the patient facts it
concerns (PLATFORM_AUTHOR_RULES says so); before, the check refused the patient ids and every such statement went to
REPAIR (staging round 1: 4 of 4 plans)."""
import unittest

import test_engine as t
from uzcure_v4 import engine as v4


class EvidenceChannel(unittest.TestCase):
    def setUp(self):
        self.h = t.CheckRules()
        self.c = self.h.ctx()
        self.p = self.h.plan(self.c)
        self.st = next(s for s in self.p["statements"] if s["channel"] == "GENERAL_EVIDENCE")

    def channel_errors(self):
        return [e for e in self.h.errors(v4.check(self.p, self.c, t.REG)[0]) if "channel" in e]

    def test_evidence_with_the_patient_facts_it_concerns_passes(self):
        self.st["source_ids"] = ["E1", "F1", "M1"]
        self.assertEqual(self.channel_errors(), [])

    def test_patient_facts_without_any_evidence_are_refused(self):
        self.st["source_ids"] = ["F1", "M1"]
        self.assertTrue(self.channel_errors())

    def test_unknown_id_is_refused(self):
        self.st["source_ids"] = ["E1", "F99"]
        self.assertTrue(self.channel_errors())


if __name__ == "__main__":
    unittest.main()
