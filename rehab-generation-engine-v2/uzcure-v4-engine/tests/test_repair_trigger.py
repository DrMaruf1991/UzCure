"""A0 (2026-11-24): why a repair ran is recorded before the first verdicts are merged away."""
import unittest

import test_engine as t


class RepairTrigger(unittest.TestCase):
    def test_trigger_recorded_on_repair(self):
        job, f = t.run("repair")
        self.assertIn("repair", f.calls)
        rt = job["repair_trigger"]
        self.assertEqual(set(rt), {"verify", "check_errors", "check_error_kinds", "language",
                                   "first_pass_verdicts", "first_pass_codes"})
        self.assertTrue(rt["verify"] or rt["check_errors"] or rt["language"])  # something sent it to repair
        self.assertGreater(sum(rt["first_pass_verdicts"].values()), 0)

    def test_trigger_recorded_without_repair(self):
        job, f = t.run("ok")
        self.assertNotIn("repair", f.calls)
        rt = job["repair_trigger"]
        self.assertEqual(rt["verify"], [])
        self.assertEqual(rt["check_errors"], [])
        self.assertGreater(rt["first_pass_verdicts"]["SUPPORTED"], 0)


if __name__ == "__main__":
    unittest.main()
