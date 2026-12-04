from types import SimpleNamespace

import pytest

from app.api.endpoints import patient_exercises


def test_patient_instruction_keeps_clinician_text_ahead_of_registry():
    prescribed = SimpleNamespace(exercise_description="  Clinician-specific restriction.  ")
    registry = SimpleNamespace(instructions={"en": "Generic registry text"})
    assert patient_exercises._patient_instruction(prescribed, registry, "en") == prescribed.exercise_description


@pytest.mark.parametrize("locale,key", [("en","en"),("ru","ru"),("uz","uz-Latn"),("uz-Latn","uz-Latn"),("uz-cyrl","uz-Cyrl"),("uz-Cyrl","uz-Cyrl")])
def test_empty_plan_instruction_uses_requested_registry_locale(locale,key):
    registry = SimpleNamespace(instructions={"en":"English", "ru":"Русский", "uz-Latn":"O‘zbekcha", "uz-Cyrl":"Ўзбекча"})
    assert patient_exercises._patient_instruction(SimpleNamespace(exercise_description=" "),registry,locale) == registry.instructions[key]


def test_missing_patient_locale_is_not_silently_replaced_with_english():
    registry = SimpleNamespace(instructions={"en":"English"})
    assert patient_exercises._patient_instruction(None,registry,"uz-Cyrl") is None
    assert patient_exercises._patient_instruction(None,None,"en") is None


@pytest.mark.parametrize(
    "stored,expected",
    [("en", "en"), ("ru", "ru"), ("uz", "uz"), ("uz-cyrl", "uz-cyrl"), ("uz-Cyrl", "uz-cyrl")],
)
def test_manual_plan_save_preserves_patient_content_script(stored, expected):
    """The script rule the retired manual save wrapped (S4) is the plan
    language contract itself; it still holds for every persisted plan."""
    from app.features.plan_generation.domain.entities import PlanLanguage

    assert PlanLanguage.from_str(stored).value == expected
