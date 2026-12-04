"""DrMaruf's audit 2026-11-22, patient 215: a trauma patient read 'Passive ankle movement after spinal cord injury' and
'... in complex regional pain syndrome'. A registry name naming a condition the patient does not have is shown by its
neutral name; a patient who has that condition keeps the registry name."""
import json
import unittest
from types import SimpleNamespace

from uzcure_v4 import registry as R

ROW = {"exercise_id": "NEURO_SCI_LL_ANKLE_ROM_001",
       "display_name": {"en": "Passive Ankle Movement After Spinal Cord Injury", "ru": "ru-sci", "uz": "uz-sci",
                        "uz-Latn": "uz-sci", "uz-Cyrl": "cy-sci"}}
NEUTRAL = {"NEURO_SCI_LL_ANKLE_ROM_001": {"named_codes": ["sci_incomplete", "sci_complete"], "en": "Passive Ankle Movement",
                                          "ru": "Пассивные движения в голеностопном суставе",
                                          "uz-Latn": "To'piq bo'g'imini passiv harakatlantirish",
                                          "uz-Cyrl": "Тўпиқ бўғимини пассив ҳаракатлантириш"}}
REG = SimpleNamespace(neutral=NEUTRAL)


class NeutralNames(unittest.TestCase):
    def test_patient_without_the_named_condition_reads_the_neutral_name(self):
        shown = R.shown_name(REG, ROW, ["ankle_weakness", "chronic_pain"])
        self.assertEqual(shown["en"], "Passive Ankle Movement")
        self.assertEqual(shown["uz-Cyrl"], "Тўпиқ бўғимини пассив ҳаракатлантириш")
        self.assertEqual(shown["uz"], shown["uz-Latn"])

    def test_patient_with_the_named_condition_keeps_the_registry_name(self):
        self.assertEqual(R.shown_name(REG, ROW, ["sci_incomplete"])["en"], ROW["display_name"]["en"])

    def test_row_without_a_neutral_entry_is_unchanged(self):
        other = {"exercise_id": "X", "display_name": {"en": "Knee extension in sitting"}}
        self.assertEqual(R.shown_name(REG, other, []), other["display_name"])

    def test_shipped_data_is_complete_and_never_names_what_it_removed(self):
        data = json.loads((R.PKG_DATA / "neutral_names.json").read_text())["names"]
        self.assertGreater(len(data), 100)
        for eid, n in data.items():
            for k in ("en", "ru", "uz-Latn", "uz-Cyrl"):
                self.assertTrue(n[k].strip(), (eid, k))
        sci = data.get("NEURO_SCI_LL_ANKLE_ROM_001")
        self.assertIsNotNone(sci)
        self.assertNotIn("spinal", sci["en"].lower())

    def test_platform_and_render_use_the_shown_name(self):
        import inspect
        from uzcure_v4 import engine as E, platform as PL
        self.assertIn("shown_name(", inspect.getsource(PL.author))
        self.assertIn("shown_name(", inspect.getsource(E.collect_registry_texts))
        self.assertIn("shown_name(", inspect.getsource(E.render))


if __name__ == "__main__":
    unittest.main()
