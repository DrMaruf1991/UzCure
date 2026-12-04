"""X3 (2026-11-24): a negation lost in Uzbek (Latin or Cyrillic) is refused like a Russian one."""
import unittest

from uzcure_v4 import engine as E

KEPT = [("Do not bend the hip past 90 degrees.", "Son boʻgʻimini 90 darajadan ortiq bukmang.", "uz-Latn"),
        ("No aspiration was observed.", "Aspiratsiya kuzatilmadi.", "uz-Latn"),
        ("Avoid deep squatting until 12 weeks after surgery.", "Operatsiyadan keyin 12 hafta oʻtguniga qadar chuqur choʻkkalashdan saqlaning.", "uz-Latn"),
        ("Use the cane, not the frame.", "Yurgich oʻrniga hassadan foydalaning.", "uz-Latn"),
        ("Walk no more than 50 m.", "Koʻpi bilan 50 m yuring.", "uz-Latn"),
        ("Do not cross the legs.", "Оёқларни чалиштирманг.", "uz-Cyrl"),
        ("Avoid internal rotation.", "Ичкарига буришдан сақланинг.", "uz-Cyrl"),
        ("Confirm amnesia is not ongoing.", "Амнезия давом этмаётганини тасдиқланг.", "uz-Cyrl")]
LOST = [("Do not bend the hip past 90 degrees.", "Son boʻgʻimini 90 darajadan ortiq buking.", "uz-Latn"),
        ("Avoid kneeling.", "Тиз чўкинг.", "uz-Cyrl")]


class UzNegation(unittest.TestCase):
    def test_kept_negation_passes(self):
        for en, uz, lang in KEPT:
            with self.subTest(uz=uz):
                self.assertIsNone(E.check_translation(en, uz, lang))

    def test_lost_negation_is_refused(self):
        for en, uz, lang in LOST:
            with self.subTest(uz=uz):
                self.assertEqual(E.check_translation(en, uz, lang), "negation lost")


if __name__ == "__main__":
    unittest.main()
