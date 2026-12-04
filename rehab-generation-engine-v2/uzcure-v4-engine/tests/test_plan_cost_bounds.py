"""Plan cost bounds (production 2026-12-02, six complex cases: 390k-1.28M input tokens per plan, 6x 2026-11-29).

Measured causes bounded here without removing or changing any clinical content:
  1. index_condition rows were searched for EVERY condition code ASSESS listed (1-20 for the same case): only the first
     INDEX_CODES_MAX codes, in ASSESS order, are searched;
  2. REPAIR re-sent the candidate packet as a new prompt: it now repeats AUTHOR's exact system and user text first, so
     the provider can serve that prefix from its prompt cache.
Card size (recorded_clinical_profile, ~76% of a card) is NOT changed: its full safety block and withholding markers
are a deliberate contract (test_withholding_v10_contract); trimming them is the registry owner's decision.
"""
import json
import math
import unittest
from unittest.mock import patch

from uzcure_v4 import core, engine
from uzcure_v4.registry import PKG_DATA, Registry


def vocab_codes(n):
    vmap = json.loads((PKG_DATA / "condition_vocab.json").read_text())["map"]
    raws = {}
    for raw, v in sorted(vmap.items()):
        if v["group"] != "non_diagnostic":
            raws.setdefault(v["code"], raw)
    return list(raws.items())[:n]


class IndexCodes(unittest.TestCase):
    def test_first_codes_in_assessment_order_without_repeats(self):
        codes = ["stroke", "dysphagia", "stroke", "diabetes_mellitus", "constipation"]
        self.assertEqual(engine.retrieval_index_codes(codes, 3), frozenset({"stroke", "dysphagia", "diabetes_mellitus"}))
        self.assertEqual(engine.retrieval_index_codes(codes, 0), frozenset())
        self.assertEqual(engine.retrieval_index_codes([], 3), frozenset())
        self.assertEqual(engine.retrieval_index_codes(None, 3), frozenset())

    def test_many_codes_offer_at_most_three_codes_worth_of_rows_per_need(self):
        """16 codes with 6 coded rows each: before, every need was offered 6 + 16*6 = 102 rows."""
        pairs = vocab_codes(16)
        raw = []
        for n, (code, raw_name) in enumerate(pairs):
            for m in range(6):
                raw.append({"exercise_id": f"C{n:02d}{m}", "canonical_name": f"Drill {n}-{m}", "specialty": "msk",
                            "applicable_conditions": [raw_name]})
        raw += [{"exercise_id": f"A{i:03d}", "canonical_name": f"Activity {i}", "specialty": "msk"} for i in range(20)]
        reg = Registry(raw)
        reg.vecs = [[math.cos(i * 0.001), math.sin(i * 0.001)] for i in range(len(reg.rows))]
        codes = [c for c, _ in pairs]
        assessment = {
            "facts": [], "restrictions": [], "medications": [], "care_needs": [], "condition_codes": codes,
            "comorbidity_codes": [], "unmapped_conditions": [],
            "retrieval_needs": [{"id": "N1", "goal_en": "walking", "search_query_en": "walking",
                                 "activity_query_en": "walking", "requested_by_doctor": True}],
            "safety_domains": [], "phased_progression": {"needed": False, "reason_en": ""}, "acute_status": "stable",
            "red_flags": [], "plan_duration_days": 28, "missing_information": [], "input_language": "en",
            "summary_en": "synthetic"}
        seen, job = {}, {}

        class Stop(Exception):
            pass

        def llm(step, model, effort, system, user, *args, **kwargs):
            if not seen:
                seen["assess"] = True
                return assessment
            seen["user"] = json.loads(user) if isinstance(user, str) else user
            raise Stop()

        with patch("uzcure_v4.core.llm_json", side_effect=llm), \
                patch("uzcure_v4.core.embed", side_effect=lambda texts, *a: ([[1.0, 0.0] for _ in texts], {})):
            with self.assertRaises(Stop):
                engine.run("Synthetic adult case.", engine.V4_CFG, reg, [], job)
        groups = seen["user"]["candidate_groups_by_need"]["N1"]
        self.assertLessEqual(len(groups["index_condition"]), 3 * engine.V4_CFG["k"])
        searched = set(job["retrieval_trace"]["N1"]["index_codes_searched"])
        self.assertEqual(searched, set(codes[:3]))
        self.assertEqual(job["retrieval_trace"]["N1"]["condition_codes"], sorted(codes), "all codes stay recorded")
        coded = {r["exercise_id"]: set(r.get("_codes") or ()) for r in reg.rows}
        for eid in groups["index_condition"]:
            self.assertTrue(coded[eid] & searched, eid)


class RepairSharesAuthorPrefix(unittest.TestCase):
    def test_repair_repeats_author_system_and_user_exactly_and_adds_its_input_after(self):
        from tests.test_engine import Fake, run  # the engine test harness
        calls = []
        f = Fake("repair")
        orig = f.llm_json

        def spy(step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
            calls.append({"name": name, "system": system, "user": user, "after": after, "model": model, "effort": effort})
            return orig(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
        f.llm_json = spy
        run("repair", f)
        authors = [c for c in calls if c["name"] == "author"]
        self.assertEqual(len(authors), 2, "AUTHOR and REPAIR")
        author, repair = authors
        self.assertIsNone(author["after"])
        self.assertEqual(repair["system"], author["system"])
        self.assertEqual(repair["user"], author["user"])
        self.assertEqual((repair["model"], repair["effort"]), (author["model"], author["effort"]),
                         "the reasoning effort is part of the cached prefix")
        self.assertIsInstance(author["user"], str)
        self.assertEqual(repair["after"][0]["role"], "developer")
        self.assertEqual(repair["after"][0]["content"], engine.REPAIR_RULES.strip())
        rep = json.loads(repair["after"][1]["content"])
        self.assertEqual(set(rep), {"previous_plan", "findings", "code_violations"})
        self.assertTrue(rep["findings"] or rep["code_violations"])

    def test_wire_body_puts_the_shared_prefix_first(self):
        sent = {}

        def fake_openai(kind, body, deadline, timeout_s):
            sent.update(body)
            return {"status": "completed", "usage": {}, "output": [
                {"type": "message", "content": [{"type": "output_text", "text": "{}"}]}]}
        with patch("uzcure_v4.core._openai", side_effect=fake_openai):
            core.llm_json({}, "gpt-6-sol", "low", "SYS", "USER", {"type": "object"}, "author",
                          after=[{"role": "developer", "content": "RULES"}, {"role": "user", "content": "{}"}])
        self.assertEqual([m["role"] for m in sent["input"]], ["system", "user", "developer", "user"])
        self.assertEqual(sent["input"][0]["content"], "SYS")
        self.assertEqual(sent["input"][1]["content"], "USER")


if __name__ == "__main__":
    unittest.main()
