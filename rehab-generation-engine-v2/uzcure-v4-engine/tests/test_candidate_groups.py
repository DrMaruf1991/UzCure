"""Proposed engine test (tests/test_candidate_groups.py). Not in the checkout; run so far only on a scratch copy.

slot_search makes ONE activity ranking of the whole registry and cuts two groups from it: the k best rows for the
activity, and for each condition code of the patient the k best rows recording that code. Neither group is cut to
make room for the other. Synthetic registries only: row number = dense rank.
"""
import json
import math
import unittest
from unittest.mock import patch

from uzcure_v4 import engine
from uzcure_v4.registry import PKG_DATA, Registry

ACL, MEN = "acl_reconstruction", "meniscus_repair"


def raw_condition(code):
    vocab = json.loads((PKG_DATA / "condition_vocab.json").read_text())["map"]
    return next(raw for raw, v in sorted(vocab.items()) if v["code"] == code and v["group"] != "non_diagnostic")


def registry(coded=None, names=None, n=140):
    """n rows on a quarter circle: the query [1, 0] ranks row i at dense rank i. coded: {row: [codes]}."""
    coded, names = coded or {}, names or {}
    rows = [{"exercise_id": f"R{i:03d}", "canonical_name": names.get(i, f"Drill {i}"), "specialty": "msk",
             "applicable_conditions": [raw_condition(c) for c in coded.get(i, [])]} for i in range(n)]
    reg = Registry(rows)
    reg.vecs = [[math.cos(i * 0.01), math.sin(i * 0.01)] for i in range(n)]
    return reg


def search(reg, codes, k=6, keep=None, query="--"):
    rows, groups = engine.slot_search(reg, query, [1.0, 0.0], frozenset(codes) if codes is not None else None, k, keep)
    return [r["exercise_id"] for r in rows], groups


def name(*numbers):
    return [f"R{i:03d}" for i in numbers]


def rows_with_dose():
    from pathlib import Path
    from uzcure_v4.registry import rows_from_file
    return rows_from_file(str(Path(__file__).resolve().parent / "fixtures" / "registry_sample.jsonl"))


class TwoGroupTests(unittest.TestCase):
    def test_instruction_length_and_template_shape_do_not_change_activity_rank(self):
        reg = registry(n=3)
        reg.rows[0]['instructions'] = {'en': 'Short recorded instruction.'}
        reg.rows[0]['dose_v1']['quality'] = 'template_suspect'
        for row in reg.rows[1:]:
            row['instructions'] = {'en': 'Recorded instruction. ' * 15}
        _, groups = search(reg, [], k=1)
        self.assertEqual(groups['activity'], ['R000'])

    def test_coded_row_far_down_the_ranking_is_offered_and_costs_no_activity_row(self):
        ids, groups = search(registry({15: [ACL], 120: [ACL]}), {ACL})
        self.assertEqual(groups["activity"], name(0, 1, 2, 3, 4, 5))
        self.assertEqual(groups["index_condition"], name(15, 120))
        self.assertEqual(ids, name(0, 1, 2, 3, 4, 5, 15, 120))

    def test_activity_group_is_the_same_for_every_code(self):
        reg = registry({2: [ACL], 15: [ACL], 30: [MEN]})
        expected = search(reg, set())[1]["activity"]
        for codes in ({ACL}, {MEN}, {ACL, MEN}, {"no_such_code"}, None):
            with self.subTest(codes=codes):
                self.assertEqual(search(reg, codes)[1]["activity"], expected)

    def test_no_code_unknown_code_and_none_offer_the_activity_group_only(self):
        reg = registry({15: [ACL]})
        for codes in (set(), {"no_such_code"}, None):
            with self.subTest(codes=codes):
                ids, groups = search(reg, codes)
                self.assertEqual(groups["index_condition"], [])
                self.assertEqual(ids, name(0, 1, 2, 3, 4, 5))

    def test_each_code_keeps_its_own_k_rows(self):
        """A second code with many well-ranked rows must not push out the first code's only matching row."""
        coded = {i: [MEN] for i in range(6, 20)}
        coded[40] = [ACL]
        ids, groups = search(registry(coded), {ACL, MEN})
        self.assertIn("R040", groups["index_condition"])
        self.assertEqual(groups["index_condition"], name(6, 7, 8, 9, 10, 11, 40))
        self.assertEqual(groups["activity"], name(0, 1, 2, 3, 4, 5))

    def test_row_in_both_groups_is_offered_once_and_leads_the_activity_group(self):
        ids, groups = search(registry({3: [ACL], 15: [ACL]}), {ACL})
        self.assertEqual(ids, name(3, 0, 1, 2, 4, 5, 15))
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(groups["activity"], name(0, 1, 2, 3, 4, 5), "the recorded group order is the ranking")
        self.assertEqual(groups["index_condition"], name(3, 15))

    def test_code_only_rows_never_stand_ahead_of_the_activity_group(self):
        ids, groups = search(registry({i: [ACL] for i in range(50, 60)}), {ACL})
        self.assertEqual(ids[:6], name(0, 1, 2, 3, 4, 5))
        self.assertEqual(ids[6:], name(50, 51, 52, 53, 54, 55))

    def test_filter_is_applied_before_either_cut(self):
        """Seven prehab-named rows lead the ranking: fetching 12 and then filtering would leave five."""
        names = {i: f"Prehab drill {i}" for i in range(7)}
        names.update({i: f"Preoperative drill {i}" for i in (20, 21)})
        coded = {i: [ACL] for i in (20, 21, 30, 31, 32, 33, 34, 35, 36)}
        keep = lambda r: "prehab" not in r["canonical_name"].lower() and "preoperative" not in r["canonical_name"].lower()  # noqa: E731
        ids, groups = search(registry(coded, names), {ACL}, keep=keep)
        self.assertEqual(groups["activity"], name(7, 8, 9, 10, 11, 12))
        self.assertEqual(groups["index_condition"], name(30, 31, 32, 33, 34, 35))

    def test_words_and_meaning_share_one_ranking(self):
        """A coded row the words find but the meaning ranks 121st is offered through its code, not ahead of the activity."""
        reg = registry({120: [ACL]}, {i: f"Cycling drill {i}" for i in (0, 1, 2, 120)})
        ids, groups = search(reg, {ACL}, query="cycling")
        self.assertEqual(groups["index_condition"], ["R120"])
        self.assertNotIn("R120", groups["activity"])
        self.assertEqual(ids[-1], "R120")

    def test_group_smaller_than_k_k_zero_and_k_above_row_count(self):
        reg = registry({15: [ACL]}, n=20)
        self.assertEqual(search(reg, {ACL}, k=0), ([], {"activity": [], "index_condition": []}))
        self.assertEqual(search(reg, {ACL}, k=-1), ([], {"activity": [], "index_condition": []}))
        ids, groups = search(reg, {ACL}, k=50)
        self.assertEqual(len(ids), 20)
        self.assertEqual(groups["index_condition"], ["R015"])

    def test_same_input_same_offer(self):
        reg = registry({15: [ACL], 30: [MEN]})
        self.assertEqual(search(reg, {ACL, MEN}), search(reg, {MEN, ACL}))


class RunTests(unittest.TestCase):
    """The real engine.run through RETRIEVE, stopped at the AUTHOR call, whose input is inspected."""

    class Stop(Exception):
        pass

    def author_input(self, surgery, codes=(ACL,)):
        names = {i: f"Prehab drill {i}" for i in range(7)}
        reg = registry({15: [ACL], 2: [ACL], 100: [ACL]}, names)
        assessment = {
            "facts": [{"id": "", "text_en": "ACL reconstruction", "source_quote": "ACL reconstruction",
                       "kind": "surgery" if surgery else "diagnosis", "status": "present"}],
            "restrictions": [], "medications": [], "care_needs": [], "condition_codes": list(codes),
            "comorbidity_codes": [], "unmapped_conditions": [],
            "retrieval_needs": [{"id": "N1", "goal_en": "cycling", "search_query_en": "cycling after ACL reconstruction",
                                 "activity_query_en": "--", "requested_by_doctor": True}],
            "safety_domains": [], "phased_progression": {"needed": False, "reason_en": ""}, "acute_status": "stable",
            "red_flags": [], "plan_duration_days": 28, "missing_information": [], "input_language": "en",
            "summary_en": "ACL rehabilitation"}
        seen, job = {}, {}

        def llm(step, model, effort, system, user, *args, **kwargs):
            if not seen:
                seen["assess"] = True
                return assessment
            seen["system"], seen["user"] = system, json.loads(user) if isinstance(user, str) else user
            raise self.Stop()

        def embed(texts, *args):
            return [[1.0, 0.0] for _ in assessment["retrieval_needs"]], {}  # needs only: no server-made need

        with patch("uzcure_v4.core.llm_json", side_effect=llm), patch("uzcure_v4.core.embed", side_effect=embed):
            with self.assertRaises(self.Stop):
                engine.run("Synthetic adult case: cycling after ACL reconstruction.", engine.V4_CFG, reg, [], job)
        return seen, job

    def test_both_groups_reach_author_and_the_trace(self):
        seen, job = self.author_input(surgery=True)
        groups = seen["user"]["candidate_groups_by_need"]["N1"]
        self.assertEqual(groups["activity"], name(7, 8, 9, 10, 11, 12), "prehab-named rows dropped before the cut")
        self.assertEqual(groups["index_condition"], name(15, 100), "R002 is prehab-named and this is a post-surgery case")
        offered = seen["user"]["candidates_by_need"]["N1"]
        self.assertEqual(offered, name(7, 8, 9, 10, 11, 12, 15, 100))
        self.assertEqual({c["exercise_id"] for c in seen["user"]["candidates"]}, set(offered))
        self.assertEqual(job["retrieval_trace"]["N1"]["offered_groups"], groups)
        self.assertEqual(job["retrieval_trace"]["N1"]["offered_ids"], offered)
        self.assertIn("candidate_groups_by_need", seen["system"])
        self.assertIn("never a recommendation", seen["system"])

    def test_every_offered_row_carries_its_safety_card(self):
        seen, _ = self.author_input(surgery=True)
        for card in seen["user"]["candidates"]:
            with self.subTest(exercise=card["exercise_id"]):
                for field in ("contraindications", "precautions", "allowed_phases", "safety_metadata_recording"):
                    self.assertIn(field, card)

    def test_small_code_group_still_gets_its_server_made_need(self):
        """Both rows recording the code are already offered through the code under N1. The server-made need for the
        index condition must still be made from them: only N1's ACTIVITY rows are left out of it."""
        sample = next(r for r in Registry(rows_with_dose()).rows if engine.has_registry_dose(r))
        dose = {k: sample[k] for k in ("default_sets", "default_reps", "default_hold", "default_frequency", "dosage_ranges",
                                       "instructions", "amount_requirement") if k in sample}
        raw = [{"exercise_id": f"R{i:03d}", "canonical_name": f"Drill {i}", "specialty": "msk", **dose,
                "applicable_conditions": [raw_condition(ACL)] if i in (15, 100) else []} for i in range(140)]
        reg = Registry(raw)
        reg.vecs = [[math.cos(i * 0.01), math.sin(i * 0.01)] for i in range(140)]
        self.assertTrue(engine.has_registry_dose(reg.by_id["R015"]), "fixture row must carry a usable registry dose")
        assessment = {
            "facts": [{"id": "", "text_en": "ACL reconstruction", "source_quote": "ACL reconstruction", "kind": "surgery",
                       "status": "present"}],
            "restrictions": [], "medications": [], "care_needs": [], "condition_codes": [ACL], "comorbidity_codes": [],
            "unmapped_conditions": [], "diagnosis_short_en": "ACL reconstruction",
            "retrieval_needs": [{"id": "N1", "goal_en": "cycling", "search_query_en": "cycling after ACL reconstruction",
                                 "activity_query_en": "--", "requested_by_doctor": True}],
            "safety_domains": [], "phased_progression": {"needed": False, "reason_en": ""}, "acute_status": "stable",
            "red_flags": [], "plan_duration_days": 28, "missing_information": [], "input_language": "en",
            "summary_en": "ACL rehabilitation"}
        seen = {}

        def llm(step, model, effort, system, user, *args, **kwargs):
            if not seen:
                seen["assess"] = True
                return assessment
            seen["user"] = json.loads(user) if isinstance(user, str) else user
            raise self.Stop()

        with patch("uzcure_v4.core.llm_json", side_effect=llm), \
                patch("uzcure_v4.core.embed", side_effect=lambda texts, *a: ([[1.0, 0.0] for _ in texts], {})):
            with self.assertRaises(self.Stop):
                engine.run("Synthetic adult case: cycling after ACL reconstruction.", engine.V4_CFG, reg, [], {})
        user = seen["user"]
        self.assertEqual(user["candidate_groups_by_need"]["N1"]["index_condition"], name(15, 100))
        made = [n for n in user["needs"] if n.get("server_made")]
        self.assertEqual(len(made), 1)
        self.assertEqual(user["candidates_by_need"][made[0]["id"]], name(15, 100))
        self.assertEqual(user["candidate_groups_by_need"][made[0]["id"]], {"activity": [], "index_condition": name(15, 100)})
        self.assertFalse(set(user["candidates_by_need"][made[0]["id"]]) & set(user["candidate_groups_by_need"]["N1"]["activity"]))

    def test_without_surgery_no_row_is_dropped(self):
        seen, _ = self.author_input(surgery=False)
        groups = seen["user"]["candidate_groups_by_need"]["N1"]
        self.assertEqual(groups["activity"], name(0, 1, 2, 3, 4, 5))
        self.assertEqual(groups["index_condition"], name(2, 15, 100))


if __name__ == "__main__":
    unittest.main()
