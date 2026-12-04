"""Medication identity at the translation retry boundary."""
import unittest

from uzcure_v4.engine import check_translation


class MedicineTranslationTest(unittest.TestCase):
    def test_synonym_and_wrong_substance_require_correction_before_presentation(self):
        for key in ("m0.name", "m16.name"):
            for text in ("парацетамол", "варфарин"):
                self.assertIsNotNone(check_translation("acetaminophen", text, "ru", key=key))
            self.assertIsNone(check_translation("acetaminophen", "ацетаминофен", "ru", key=key))
