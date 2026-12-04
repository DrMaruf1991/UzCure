"""A presentation must state the source's numbers - by value, in the locale's own writing.

The check compared the digit strings in order, so a correct Russian or Uzbek
translation that wrote a decimal comma ("0,5"), grouped thousands with a space
("1 000") or reordered a sentence was refused as "numeric prose drift", and one
refused path left that whole language unverified.
"""
from __future__ import annotations

import pytest

from app.features.plan_generation.application.plan_presentations import _validate_text_map

SOURCE = {"phases.0.goal": "Walk 0.5 km, then 1,000 steps; 3-5 reps, 2 sets of 10."}


@pytest.mark.parametrize("translated,language", [
    ("Пройдите 0,5 км, затем 1 000 шагов; 3–5 повторений, 2 подхода по 10.", "ru"),
    ("0,5 km yuring, keyin 1 000 qadam; 3–5 takror, 10 martadan 2 set.", "uz"),
    ("0,5 км юринг, кейин 1 000 қадам; 3–5 такрор, 10 мартадан 2 сет.", "uz-cyrl"),
])
def test_a_faithful_translation_in_each_locale_is_accepted(translated, language):
    _validate_text_map(SOURCE, {"phases.0.goal": translated}, language=language)


@pytest.mark.parametrize("translated", [
    "Пройдите 0,5 км, затем 1 000 шагов; 3–5 повторений, 2 подхода по 12.",  # changed
    "Пройдите 0,5 км, затем 1 000 шагов; 3–5 повторений, 2 подхода.",  # dropped
    "Пройдите 5 км, затем 1 000 шагов; 3–5 повторений, 2 подхода по 10.",  # 0.5 -> 5
    "Пройдите 0,5 км, затем 100 шагов; 3–5 повторений, 2 подхода по 10.",  # 1000 -> 100
])
def test_a_changed_or_missing_number_is_still_refused(translated):
    with pytest.raises(ValueError, match="numeric prose drift"):
        _validate_text_map(SOURCE, {"phases.0.goal": translated}, language="ru")
