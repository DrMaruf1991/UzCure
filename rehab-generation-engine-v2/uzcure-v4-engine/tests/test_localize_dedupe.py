"""N1 (2026-11-24): one English text is translated once and its translation reaches every key that carries it."""
import time
import unittest
from unittest import mock

from uzcure_v4 import engine as E


class LocalizeDedupe(unittest.TestCase):
    def run_localize(self, texts, fail=()):
        sent = []

        def fake(step, model, effort, system, user, schema, name, *a, **k):
            items = user["items"]
            sent.extend(i["text"] for i in items)
            return {"items": [{"key": i["key"], "text": "TR " + i["text"]} for i in items if i["text"] not in fail]}
        cfg = {**E.V4_CFG}
        with mock.patch.object(E.P, "llm_json", side_effect=fake):
            tr, missing, calls = E.localize(texts, cfg, [], time.monotonic() + 300, [], "ru", ("ru",))
        return tr, missing, sent

    def test_duplicate_english_is_sent_once_and_shared(self):
        # no negation in these sentences: the fake translation must pass the code checks (no retry round)
        texts = {"a": "Keep the hip within 90 degrees.", "b": "Walk 10 m with the frame.",
                 "c": "Keep the hip within 90 degrees.", "d": "Keep the hip within 90 degrees. "}
        tr, missing, sent = self.run_localize(texts)
        self.assertEqual(sent.count("Keep the hip within 90 degrees."), 1)
        self.assertEqual(len(sent), 2)
        self.assertEqual(tr["ru"]["a"], tr["ru"]["c"])
        self.assertEqual(tr["ru"]["a"], tr["ru"]["d"])
        self.assertEqual(set(tr["ru"]), set(texts))

    def test_no_duplicates_behaves_as_before(self):
        texts = {"a": "One.", "b": "Two."}
        tr, missing, sent = self.run_localize(texts)
        self.assertEqual(sorted(sent), ["One.", "Two."])
        self.assertEqual(set(tr["ru"]), {"a", "b"})

    def test_a_failed_shared_text_is_missing_under_every_key(self):
        texts = {"a": "Same.", "b": "Same.", "c": "Other."}
        tr, missing, sent = self.run_localize(texts, fail=("TR Same.", "Same."))
        keys = {m["key"] for m in missing if m["lang"] == "ru"}
        self.assertTrue({"a", "b"} <= keys)
        self.assertNotIn("c", keys)


if __name__ == "__main__":
    unittest.main()
