"""The model gets each repeated registry value once; nothing is lost (2026-12-03)."""
import json
import unittest

from uzcure_v4 import core
from test_concurrent_metadata_and_evidence import registry, run


class CompactForModel(unittest.TestCase):
    def test_every_sample_card_expands_back_exactly_and_is_not_larger(self):
        reg = registry()
        for row in reg.rows:
            card = core.card(row)
            small = core.compact_for_model(card)
            with self.subTest(exercise_id=row["exercise_id"]):
                self.assertEqual(core.expand_from_model(small), card)
                self.assertLessEqual(len(json.dumps(small)), len(json.dumps(card)))

    def test_short_values_and_first_copies_stay_in_place(self):
        obj = {"a": "x" * 50, "b": "x" * 50, "c": "short", "d": "short", "e": ["y" * 50], "f": ["y" * 50]}
        small = core.compact_for_model(obj)
        self.assertEqual(small, {"a": "x" * 50, "b": "=same as a", "c": "short", "d": "short",
                                 "e": ["y" * 50], "f": "=same as e"})
        self.assertEqual(core.expand_from_model(small), obj)

    def test_author_and_verify_requests_are_sent_compact(self):
        reg = registry()
        _, provider, _ = run(reg)
        for name in ("author", "verify"):
            sent = json.dumps(provider.compact[name][0], ensure_ascii=False)
            whole = json.dumps(getattr(provider, name)[0], ensure_ascii=False)
            self.assertIn(core.REPEAT_MARK, sent, name)
            self.assertLess(len(sent), len(whole), name)


if __name__ == "__main__":
    unittest.main()
