"""DrMaruf's audit 2026-11-22, patient 215: 'every other day' must reach the platform as interval_days 2."""
import unittest

from uzcure_v4 import medication as MED


class IntervalDays(unittest.TestCase):
    def test_fixed_intervals(self):
        for text, n in (("every other day", 2), ("on alternate days", 2), ("every 3 days", 3), ("every three days", 3),
                        ("once a week", 7), ("weekly", 7), ("every 2 weeks", 14)):
            self.assertEqual(MED.interval_days(text), n, text)

    def test_not_a_fixed_interval(self):
        for text in ("daily", "twice daily", "3 times a week", "as needed", "every six months", "", None,
                     "two times weekly", "every morning"):
            self.assertIsNone(MED.interval_days(text), text)
