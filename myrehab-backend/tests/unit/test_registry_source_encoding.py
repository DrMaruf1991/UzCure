from __future__ import annotations

import runpy
from pathlib import Path


BACKEND = Path(__file__).resolve().parents[2]
REGISTRY_DIR = BACKEND / "app" / "services" / "registries"
MOJIBAKE_MARKERS = ("Ã", "Â", "â€", "ðŸ", "�", "—", "В°", "Ð", "Ñ")


def test_registry_sources_contain_no_known_encoding_corruption():
    findings: list[str] = []
    for path in sorted(REGISTRY_DIR.glob("*_registry.py")):
        text = path.read_text(encoding="utf-8")
        for line_number, line in enumerate(text.splitlines(), 1):
            for marker in MOJIBAKE_MARKERS:
                if marker in line:
                    findings.append(f"{path.name}:{line_number}:{marker}")
            if any(0x80 <= ord(character) <= 0x9F for character in line):
                findings.append(f"{path.name}:{line_number}:C1-control")
    assert findings == []


def test_halliwick_pool_temperature_keeps_exact_degree_symbol_and_range():
    namespace = runpy.run_path(str(REGISTRY_DIR / "neuro_registry.py"))
    registry = namespace["NEURO_REGISTRY"]
    value = registry["NEURO_HALLIWICK_001"]["equipment_needed"]
    assert value == ["Therapeutic pool (33-34°C)"]
    assert ord(value[0][-3]) == 0x00B0


def test_cardiac_power_training_identity_matches_its_fast_concentric_technique():
    namespace = runpy.run_path(str(REGISTRY_DIR / "cardiac_registry.py"))
    exercise = namespace["CARDIAC_EXERCISE_REGISTRY"]["CR_EXT_POWER_001"]

    assert exercise["canonical_name"] == ("Low-Load, High-Velocity Power Training - Cardiac")
    # v1143: the registry carries the reviewed four-language name, the same text
    # the database and the registry CSV hold (it used to keep an older English).
    assert exercise["display_name"] == {
        "en": "Low-Load Power Training with Fast Lifting",
        "ru": "Скоростно-силовая тренировка с низкой нагрузкой и быстрым подъёмом",
        "uz": "Kam yuklama bilan tez koʻtarishga qaratilgan quvvat mashqi",
        "uz-Cyrl": "Кам юклама билан тез кўтаришга қаратилган қувват машқи",
    }
    assert "30-50% 1RM fast concentric / slow eccentric" in exercise["precautions"]
    assert exercise["version"] == "1.1"
    assert "Low Velocity" not in " ".join(
        [exercise["canonical_name"], *exercise["display_name"].values()]
    )
