"""Privacy scrub: what leaves the service toward a provider. No network."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from uzcure_v4.core import prepare  # noqa: E402


class Privacy(unittest.TestCase):
    def test_patterns(self):
        out, rem = prepare("Patient: John Smith. Date of birth: 12.03.1958. Surgery 01.10.2026. Tel +998 90 123 45 67.")
        self.assertNotIn("John", out)
        self.assertNotIn("1958", out)
        self.assertIn("01.10.2026", out)  # clinical date kept
        self.assertEqual(sorted(r["kind"] for r in rem), ["dob", "name", "phone"])

    def test_clinical_words_kept(self):
        self.assertEqual(prepare("Patient: Female, 67, knee OA.")[1], [])
        self.assertIn("alignment", prepare("Patient Ali, 67, alignment ok.", ["Ali"])[0])

    def test_known_identifier_with_pattern_name(self):
        out, _ = prepare("Patient: John Smith, knee OA.", ["Smith"])
        self.assertNotIn("John", out)
        self.assertNotIn("Smith", out)

    def test_inflected_names(self):
        out, _ = prepare("Bemor Aliyev Vali, Aliyevga tizza og'rig'i. Aliyevning qizi yordam beradi.", ["Vali Aliyev"])
        self.assertNotIn("Aliyev", out)
        self.assertNotIn("Vali", out)
        out, _ = prepare("Пациент Иванов, Иванову назначена ЛФК.", ["Иванов Иван"])
        self.assertNotIn("Иванов", out)


if __name__ == "__main__":
    unittest.main()
