"""Multi-language script compliance (Step 119).

Realistic clinical text in Uzbek Latin, Uzbek Cyrillic, Russian and English is
written in the script its language demands, and text in the other script is
caught. Script only: the word-list `looks_compliant` (English/Uzbek function
words, Russian-only letters) is deleted (SPEC-X4); telling one language from
another inside a script is the model's recognition, not a server word list.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import (
    expected_script,
    observed_script,
    script_mismatch_paths,
)


_UZBEK_LATIN_PLAN_FRAGMENT = """
PHASE I (1-hafta) — O'tkir bosqich.
Maqsad: og'riq nazorati va to'rt boshli mushak faolligini saqlash.

Mashqlar:
- Quad set: 3 to'plam × 10 takror, kuniga 3 marta. To'rt boshli mushakni
  qisib 5 soniya ushlab turing.
- Heel slide: tovonni asta-sekin tortish, tizza bukilishini oshirish.
- Ankle pump: to'piqni yuqoriga-pastga harakatlantirish, qon aylanishini
  yaxshilash uchun.

Xavfsizlik ogohlantirishlari: yiqilib tushish xavfi, og'riq ortib ketsa
mashqni to'xtatish.
"""

_UZBEK_CYRILLIC_PLAN_FRAGMENT = """
ФАЗА I (1-ҳафта) — Ўткир босқич.
Мақсад: оғриқ назорати ва тўрт бошли мушакни сақлаш.

Машқлар:
- Квадрицепс изометрик қисиш: 3 тўплам × 10 такрор.
- Тўпиқ насоси.

Хавфсизлик: йиқилиш хавфи, оғриқ ортса машқни тўхтатиш керак.
"""

_RUSSIAN_PLAN_FRAGMENT = """
ФАЗА I (1 неделя) — Острый период.
Цель: контроль боли и сохранение силы четырёхглавой мышцы.

Упражнения:
- Изометрическое сокращение квадрицепса: 3 подхода × 10 повторений.
- Скольжение пятки по кушетке для увеличения сгибания в колене.
- Помпа стопой для профилактики тромбоза.

Безопасность: риск падения; при усилении боли прекратить упражнение.
"""

_ENGLISH_PLAN_FRAGMENT = """
PHASE I (Week 1) — Acute phase.
Goal: pain control and preservation of quadriceps strength.

Exercises:
- Quad set: 3 sets × 10 reps, three times daily.
- Heel slide: progressive knee flexion in supine.
- Ankle pump: dorsiflexion / plantarflexion for DVT prophylaxis.

Safety: fall risk; stop the exercise if pain increases.
"""


@pytest.mark.parametrize(
    "text,language",
    [
        (_UZBEK_LATIN_PLAN_FRAGMENT, PlanLanguage.UZ),
        (_UZBEK_CYRILLIC_PLAN_FRAGMENT, PlanLanguage.UZ_CYRILLIC),
        (_RUSSIAN_PLAN_FRAGMENT, PlanLanguage.RU),
        (_ENGLISH_PLAN_FRAGMENT, PlanLanguage.EN),
    ],
)
def test_compliant_fragments_pass(text, language):
    assert observed_script(text) == expected_script(language), (
        f"Realistic {language.value} clinical text should pass — "
        f"first 80 chars: {text[:80]!r}"
    )
    assert script_mismatch_paths({"goal": text}, language) == []


@pytest.mark.parametrize(
    "text,wrong_language",
    [
        (_ENGLISH_PLAN_FRAGMENT, PlanLanguage.RU),  # Latin text labelled RU -> rejected
        (_ENGLISH_PLAN_FRAGMENT, PlanLanguage.UZ_CYRILLIC),  # Latin text labelled uz-Cyrl -> rejected
        (_UZBEK_CYRILLIC_PLAN_FRAGMENT, PlanLanguage.EN),  # Cyrillic UZ as EN -> rejected
        (_RUSSIAN_PLAN_FRAGMENT, PlanLanguage.UZ),  # Russian as uz (Latin) -> rejected
    ],
)
def test_wrong_script_rejected(text, wrong_language):
    assert observed_script(text) != expected_script(wrong_language)
    assert script_mismatch_paths({"goal": text}, wrong_language) == ["goal"]
