"""Multi-language compliance test (Step 119).

Confirms `looks_compliant` accepts realistic clinical text samples in
Uzbek Latin, Uzbek Cyrillic, Russian, and English; rejects obvious leaks.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.domain import PlanLanguage
from app.features.plan_generation.infrastructure.language_check import (
    looks_compliant,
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
    assert looks_compliant(text, language) is True, (
        f"Realistic {language.value} clinical text should pass — "
        f"first 80 chars: {text[:80]!r}"
    )


@pytest.mark.parametrize(
    "text,wrong_language",
    [
        # UZ shares the Latin alphabet with EN, so UZ enforcement rejects English
        # only on HIGH confidence (several English function words + no Uzbek
        # signal). A clearly-English plan labelled UZ is now rejected (audit C-8).
        (_ENGLISH_PLAN_FRAGMENT, PlanLanguage.UZ),  # English text labeled UZ → rejected
        (_ENGLISH_PLAN_FRAGMENT, PlanLanguage.RU),  # English text labeled RU → rejected
        (_UZBEK_CYRILLIC_PLAN_FRAGMENT, PlanLanguage.EN),  # Cyrillic UZ as EN → rejected
        (_RUSSIAN_PLAN_FRAGMENT, PlanLanguage.EN),  # Russian as EN → rejected
    ],
)
def test_wrong_language_rejected(text, wrong_language):
    assert looks_compliant(text, wrong_language) is False
