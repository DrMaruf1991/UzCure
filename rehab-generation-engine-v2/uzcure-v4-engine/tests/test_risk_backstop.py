"""A documented risk the assessment marked on nothing keeps one precaution (data/clinical_rules.json detect_en).

Origin: final sealed PMC measurement 2026-11-22 - f02 'VTE prophylaxis was provided' (marked none) and f14
'post-session blood pressure 157/91' (no risk type covered blood pressure) lost their safety alerts.
"""
import unittest

from uzcure_v4 import engine as E


def fact(fid, text, status="present", risk="none"):
    return {"id": fid, "text_en": text, "status": status, "safety_risk": risk, "kind": "history"}


class RiskBackstop(unittest.TestCase):
    def test_vte_prophylaxis_marked(self):  # f02
        a = {"facts": [fact("F1", "Venous thromboembolism prophylaxis was provided until the foot was plantigrade.")],
             "medications": []}
        self.assertEqual(E.backstop_risks(a), ["F1"])
        self.assertEqual(a["facts"][0]["safety_risk"], "vte_or_bleeding")
        self.assertEqual(a["facts"][0]["risk_source"], "rule")

    def test_post_exercise_blood_pressure_marked(self):  # f14
        a = {"facts": [fact("F1", "Post-session blood pressure declined from 157/91 mmHg to 126/74 mmHg.")], "medications": []}
        E.backstop_risks(a)
        self.assertEqual(a["facts"][0]["safety_risk"], "exertional_cardiorespiratory")

    def test_type_already_marked_is_not_remarked(self):
        a = {"facts": [fact("F1", "High fall risk", risk="fall_risk"), fact("F2", "Recurrent falls")], "medications": []}
        self.assertEqual(E.backstop_risks(a), [])
        self.assertEqual(a["facts"][1]["safety_risk"], "none")

    def test_one_fact_per_missing_type(self):
        a = {"facts": [fact("F1", "Hypertension"), fact("F2", "Blood pressure 150/90")], "medications": []}
        self.assertEqual(E.backstop_risks(a), ["F1"])

    def test_second_matching_type_used_when_first_present(self):
        a = {"facts": [fact("F1", "Orthostatic hypotension", risk="orthostatic_hypotension"),
                       fact("F2", "Blood pressure drops on standing from 134/70 to 108/62")], "medications": []}
        E.backstop_risks(a)
        self.assertEqual(a["facts"][1]["safety_risk"], "exertional_cardiorespiratory")

    def test_absent_fact_not_marked(self):
        a = {"facts": [fact("F1", "No deep vein thrombosis", status="absent")], "medications": []}
        self.assertEqual(E.backstop_risks(a), [])

    def test_absent_or_uncertain_tag_does_not_cover_present_risk(self):
        for status in ("absent", "uncertain"):
            with self.subTest(status=status):
                a = {"facts": [fact("F0", "Earlier fall risk", status=status, risk="fall_risk"),
                               fact("F1", "Recurrent falls")], "medications": []}
                self.assertEqual(E.backstop_risks(a), ["F1"])
                self.assertEqual(a["facts"][1]["safety_risk"], "fall_risk")

    def test_stopped_tag_does_not_cover_current_medicine(self):
        a = {"facts": [], "medications": [
            {"id": "M0", "name_generic_en": "enoxaparin", "status_in_case": "stopped", "safety_risk": "vte_or_bleeding"},
            {"id": "M1", "name_generic_en": "enoxaparin", "status_in_case": "current", "safety_risk": "none"}]}
        self.assertEqual(E.backstop_risks(a), ["M1"])
        self.assertEqual(a["medications"][1]["safety_risk"], "vte_or_bleeding")

    def test_known_false_matches_not_marked(self):
        a = {"facts": [fact("F1", "Passed swallow screen"), fact("F2", "Oxygen saturation falls from 97% to 93%"),
                       fact("F3", "Weight-bearing pain 4/10")], "medications": []}
        E.backstop_risks(a)
        risks = {f["id"]: f["safety_risk"] for f in a["facts"]}
        self.assertNotEqual(risks["F1"], "dysphagia_aspiration")
        self.assertNotEqual(risks["F2"], "fall_risk")
        self.assertNotEqual(risks["F3"], "joint_or_fixation_precaution")

    def test_current_medicine_marked_stopped_not(self):
        a = {"facts": [], "medications": [
            {"id": "M1", "name_generic_en": "enoxaparin", "name_as_written": "Clexane", "status_in_case": "current", "safety_risk": "none"},
            {"id": "M2", "name_generic_en": "insulin detemir", "name_as_written": "", "status_in_case": "stopped", "safety_risk": "none"}]}
        self.assertEqual(E.backstop_risks(a), ["M1"])
        self.assertEqual(a["medications"][0]["safety_risk"], "vte_or_bleeding")
        self.assertEqual(a["medications"][1]["safety_risk"], "none")

    def test_every_rule_has_source_and_patterns(self):
        for code, r in E.RISK_TYPES.items():
            self.assertTrue(r.get("source"), code)
            self.assertTrue(r.get("detect_en"), code)


if __name__ == "__main__":
    unittest.main()


class NoOverTriage(unittest.TestCase):
    """Preview tests 2026-11-22: ordinary high blood pressure (158/94 after exercise), earlier falls and dizziness on rising
    became acute red flags (ACUTE_ACTIVATION_REVIEW the doctor had to dismiss)."""
    def test_blood_pressure_is_not_in_the_prompt_risk_text_but_still_detected(self):
        ex = E.RISK_TYPES["exertional_cardiorespiratory"]
        self.assertNotIn("blood pressure", ex["counts_when"].lower())
        self.assertNotIn("hypertension", ex["counts_when"].lower())
        self.assertNotIn("blood pressure", ex["label_en"].lower())  # orthostatic hypotension legitimately names it
        self.assertIn("exertional_cardiorespiratory", E.detect_risks("Post-session blood pressure 158/94 mmHg"))

    def test_assess_defines_needs_clinician_check_narrowly(self):
        import inspect
        src = inspect.getsource(E)
        self.assertIn("needs_clinician_check for (a) a NEW or WORSENING", src)
        self.assertIn("fainting or syncope, chest pain, oxygen saturation", src)  # current exercise-limiting findings stay
        self.assertIn("a past event (earlier falls, earlier episodes)", src)

    def test_author_keeps_evidence_summaries_out_of_statements(self):
        import inspect
        self.assertIn("never a summary of what studies show", inspect.getsource(E))


class NoPegFalseMatch(unittest.TestCase):
    """DrMaruf's audit 2026-11-22, patient 213: 'Nine-Hole Peg time 46 seconds right' was marked
    dysphagia_aspiration (the PEG pattern matched case-insensitively) and forced an aspiration precaution."""
    def test_nine_hole_peg_is_no_feeding_tube(self):
        self.assertNotIn("dysphagia_aspiration", E.detect_risks("Nine-Hole Peg time 46 seconds right"))

    def test_a_real_peg_tube_still_counts(self):
        self.assertIn("dysphagia_aspiration", E.detect_risks("Fed through a PEG since March"))
        self.assertIn("dysphagia_aspiration", E.detect_risks("Percutaneous gastrostomy in place"))


class MeasuredCapacityCapsDose(unittest.TestCase):
    """DrMaruf's audit 2026-11-22, patient 214: 'three sit-to-stands in 30 seconds' measured, 2 x 10 prescribed from the
    registry; VERIFY called it only a CONCERN, so REPAIR never fixed it."""
    def test_author_and_verify_rules_present(self):
        import inspect
        src = inspect.getsource(E)
        self.assertIn("caps the starting dose even when the registry range is higher", src)
        self.assertIn("A starting dose above a capacity the case measures for the same task", src)


class MeasuredValueIsNoOrder(unittest.TestCase):
    """DrMaruf's audit 2026-11-22, patient 215: measured knee -10/95 degrees became prescribed limits in phase two."""
    def test_rule_present(self):
        import inspect
        self.assertIn("A measured value (a range of motion, a strength grade, a distance) is a FINDING", inspect.getsource(E))
