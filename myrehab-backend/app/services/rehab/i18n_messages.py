"""Localized messages for rehab pipeline modules.

Fortress, Plan Firewall and Safety Gate produce human-facing strings that
land in `doctor_review_reasons`, fortress stage `details` / `action_taken`,
safety-gate `escalation_messages`, and firewall warning/error `message`
fields. Those strings used to be hardcoded English, which leaked into
Uzbek and Russian plans.

This module is the single source of truth for those templates. The `t()`
helper is fail-safe: unknown codes come back as the code string itself so
the bug is visible, never silently swallowed.
"""

from __future__ import annotations

from typing import Any

# code -> {lang -> template}.  Templates use str.format placeholders.
# Keep codes namespaced: "fortress.*" / "firewall.*" / "safety.*" / "common.*".
MESSAGES: dict[str, dict[str, str]] = {
    # ----------------------------------------------------------------
    # COMMON
    # ----------------------------------------------------------------
    "common.doctor_review_required": {
        "uz": "Shifokor tomonidan qayta ko'rib chiqilishi shart",
        "ru": "Требуется пересмотр врачом",
        "en": "Doctor review required",
    },
    "common.doctor_review_mandatory_before_delivery": {
        "uz": "Bemorga topshirishdan oldin shifokor tomonidan majburiy ko'rib chiqilishi shart",
        "ru": "Перед передачей пациенту обязателен обязательный пересмотр врача",
        "en": "Doctor review mandatory before patient delivery",
    },
    # ----------------------------------------------------------------
    # FORTRESS — stage details (V1..V12)
    # ----------------------------------------------------------------
    "fortress.schema_ok": {
        "uz": "Barcha elementlar sxema tekshiruvidan o'tdi",
        "ru": "Все элементы прошли проверку схемы",
        "en": "All items pass schema check",
    },
    "fortress.schema_violations": {
        "uz": "Sxema buzilishlari: {issues}",
        "ru": "Нарушения схемы: {issues}",
        "en": "Schema violations: {issues}",
    },
    "fortress.registry_ok": {
        "uz": "Barcha mashqlar registrda tasdiqlandi",
        "ru": "Все упражнения подтверждены в реестре",
        "en": "All exercises verified in registry",
    },
    "fortress.registry_removed": {
        "uz": "{count} ta mashq registrda topilmadi va o'chirildi: {items}",
        "ru": "Удалено {count} упражнений, отсутствующих в реестре: {items}",
        "en": "Removed {count} exercises not in registry: {items}",
    },
    "fortress.dose_ok": {
        "uz": "Barcha dozalar registr chegaralarida",
        "ru": "Все дозировки в пределах реестра",
        "en": "All doses within registry envelope",
    },
    "fortress.dose_clamped": {
        "uz": "{count} ta mashqning dozasi xavfsiz chegaraga tushirildi",
        "ru": "Дозировка {count} упражнений приведена к безопасным пределам реестра",
        "en": "Clamped {count} exercises to registry envelope",
    },
    "fortress.contra_ok": {
        "uz": "Qarshi ko'rsatmalar bo'yicha ziddiyat yo'q",
        "ru": "Нет конфликтов противопоказаний",
        "en": "No contraindication conflicts",
    },
    "fortress.contra_removed": {
        "uz": "Qarshi ko'rsatilgan {count} ta mashq o'chirildi",
        "ru": "Удалено {count} противопоказанных упражнений",
        "en": "Removed {count} contraindicated exercises",
    },
    "fortress.drug_ok_no_tags": {
        "uz": "Tekshiriladigan dori-taqiq teglari yo'q",
        "ru": "Нет тегов, исключённых из-за лекарств",
        "en": "No drug-excluded tags to check",
    },
    "fortress.drug_ok": {
        "uz": "Dori-teg ziddiyatlari yo'q",
        "ru": "Нет конфликтов лекарство-тег",
        "en": "No drug-tag conflicts",
    },
    "fortress.drug_removed": {
        "uz": "Dori taqiqlariga mos {count} ta mashq o'chirildi",
        "ru": "Удалено {count} упражнений из-за исключённых по лекарству тегов",
        "en": "Removed {count} exercises with drug-excluded tags",
    },
    "fortress.safety_ok": {
        "uz": "Barcha xavfsizlik cheklovlari o'z joyida",
        "ru": "Все ограничения безопасности присутствуют",
        "en": "All safety restrictions present",
    },
    "fortress.safety_reinjected": {
        "uz": "{count} ta xavfsizlik qoidasi qayta qo'shildi",
        "ru": "Повторно добавлено {count} правил безопасности",
        "en": "Re-injected {count} missing safety rules",
    },
    "fortress.evidence_verified": {
        "uz": "Barcha dalil havolalari tasdiqlandi ({chunk} chunk, {registry} registr)",
        "ru": "Все ссылки на доказательства подтверждены ({chunk} chunk, {registry} реестр)",
        "en": "All evidence references verified "
        "({chunk} chunk-verified, {registry} registry-verified)",
    },
    "fortress.evidence_flagged": {
        "uz": "{count} ta element tasdiqlanmagan dalil bilan belgilandi "
        "({chunk} chunk, {registry} registr)",
        "ru": "{count} элементов помечены без подтверждённых доказательств "
        "({chunk} chunk, {registry} реестр)",
        "en": "Flagged {count} items with unverified evidence "
        "({chunk} chunk-verified, {registry} registry-verified)",
    },
    "fortress.evidence_unverified_reason": {
        "uz": "Tasdiqlanmagan dalil havolalari",
        "ru": "Неподтверждённые ссылки на доказательства",
        "en": "Unverified evidence references",
    },
    "fortress.coherence_ok_empty": {
        "uz": "Tekshiriladigan mashqlar yo'q",
        "ru": "Нет упражнений для проверки",
        "en": "No exercises to check",
    },
    "fortress.coherence_ok": {
        "uz": "Klinik uyg'unlik tekshiruvidan o'tdi: {count} mashq, eng yuqori faza hajmi {worst}",
        "ru": "Клиническая когерентность: {count} упражнений, макс. объём фазы {worst}",
        "en": "OK: {count} exercises, worst phase volume {worst}",
    },
    "fortress.coherence_excessive_volume_reason": {
        "uz": "V8: Seans hajmi juda katta",
        "ru": "V8: Избыточный объём сессии",
        "en": "V8: Excessive session volume",
    },
    "fortress.coherence_issues": {
        "uz": "Muammolar: {issues}",
        "ru": "Проблемы: {issues}",
        "en": "Issues: {issues}",
    },
    "fortress.temporal_ok": {
        "uz": "OK: faza={phase}, maks_rpe={max_rpe}",
        "ru": "OK: фаза={phase}, макс_RPE={max_rpe}",
        "en": "OK: phase={phase}, max_rpe={max_rpe}",
    },
    "fortress.temporal_phase_inappropriate_reason": {
        "uz": "V9: Fazaga mos kelmaydigan mashqlar",
        "ru": "V9: Упражнения, не соответствующие фазе",
        "en": "V9: Phase-inappropriate exercises",
    },
    "fortress.v10_ok_empty": {
        "uz": "Tekshiriladigan mashqlar yo'q",
        "ru": "Нет упражнений для проверки",
        "en": "No exercises to check",
    },
    "fortress.v10_all_appropriate": {
        "uz": "Barcha mashqlar bemor mutaxassisliklari va fazalarga mos",
        "ru": "Все упражнения соответствуют специальностям и фазам пациента",
        "en": "All exercises appropriate for patient specialties and plan phases",
    },
    "fortress.v10_advisories": {
        "uz": "Maslahatlar: {issues}",
        "ru": "Замечания: {issues}",
        "en": "Advisories: {issues}",
    },
    "fortress.v10_specialty_blocked": {
        "uz": "BLOKLANDI: {flagged}/{total} ta mashq mos kelmaydigan mutaxassislikdan",
        "ru": "ЗАБЛОКИРОВАНО: {flagged}/{total} упражнений из неподходящей специальности",
        "en": "BLOCKED: {flagged}/{total} exercises from wrong specialties",
    },
    "fortress.v10_phase_violations": {
        "uz": "Faza buzilishlari: {flagged}/{total} ta mashq o'z faza rejasiga mos kelmaydi",
        "ru": "Нарушения фазы: {flagged}/{total} упражнений не соответствуют фазе плана",
        "en": "Phase violations: {flagged}/{total} exercises inappropriate for their plan phase",
    },
    "fortress.v11_ok_no_rules": {
        "uz": "Faol ziddiyat qoidalari yo'q",
        "ru": "Нет активных правил противоречий",
        "en": "No active contradiction rules",
    },
    "fortress.v11_ok": {
        "uz": "Mashq ziddiyatlari topilmadi",
        "ru": "Противоречий упражнений не найдено",
        "en": "No exercise contradictions found",
    },
    "fortress.v11_found": {
        "uz": "{count} ta mashq ziddiyati aniqlandi",
        "ru": "Обнаружено {count} противоречий упражнений",
        "en": "{count} exercise contradictions detected",
    },
    "fortress.v11_reason": {
        "uz": "{count} ta mashq ziddiyati aniqlandi — shifokor ko'rib chiqishi shart",
        "ru": "Обнаружено {count} противоречий — требуется пересмотр врача",
        "en": "{count} exercise contradiction(s) detected — doctor must review",
    },
    "fortress.v12_ok": {
        "uz": "Barcha pipeline modullari muvaffaqiyatli ishladi",
        "ru": "Все модули пайплайна отработали успешно",
        "en": "All pipeline modules ran successfully",
    },
    "fortress.v12_modules_failed_reason": {
        "uz": "{count} ta pipeline moduli jim bajarilmadi: {details}",
        "ru": "{count} модулей пайплайна молча отказали: {details}",
        "en": "{count} pipeline module(s) failed silently: {details}",
    },
    "fortress.v12_fallback_reason": {
        "uz": "Deterministik zaxira reja — bemorga yuborishdan oldin shifokor ko'rib chiqishi shart",
        "ru": "Детерминированный резервный план — перед передачей пациенту требуется пересмотр врача",
        "en": "Deterministic fallback plan — doctor review mandatory before any patient delivery",
    },
    "fortress.safe_fallbacks_used": {
        "uz": "Xavfsiz zaxira mashqlari ishlatildi ({count} ta element)",
        "ru": "Использованы безопасные резервные упражнения ({count} шт.)",
        "en": "Safe fallbacks used ({count} items)",
    },
    "fortress.web_evidence_review": {
        "uz": "WEB_EVIDENCE_ mashqi {ex_id} shifokor tasdig'ini talab qiladi",
        "ru": "Упражнение WEB_EVIDENCE_ {ex_id} требует проверки врача",
        "en": "WEB_EVIDENCE_ exercise {ex_id} requires physician verification",
    },
    "fortress.safe_fallback_review": {
        "uz": "Xavfsiz zaxira mashqi {ex_id} — shifokor ko'rib chiqishi tavsiya etiladi",
        "ru": "Безопасное резервное упражнение {ex_id} — рекомендуется пересмотр врача",
        "en": "Safe fallback exercise {ex_id} — doctor review recommended",
    },
    "fortress.confidence_review_range": {
        "uz": "Ishonch darajasi {conf:.2f} qayta ko'rish oralig'ida (0.70-0.84)",
        "ru": "Уровень уверенности {conf:.2f} в диапазоне пересмотра (0.70-0.84)",
        "en": "Confidence {conf:.2f} in review range (0.70-0.84)",
    },
    "fortress.confidence_withheld": {
        "uz": "Ishonch darajasi {conf:.2f} — 0.70 ostida; reja USHLAB TURILDI",
        "ru": "Уровень уверенности {conf:.2f} ниже 0.70 — план УДЕРЖАН",
        "en": "Confidence {conf:.2f} below 0.70 threshold - plan WITHHELD",
    },
    "fortress.confidence_rejected": {
        "uz": "Ishonch darajasi {conf:.2f} — 0.50 ostida; reja RAD ETILDI, faqat xavfsiz zaxira",
        "ru": "Уровень уверенности {conf:.2f} ниже 0.50 — план ОТКЛОНЁН, только безопасный резерв",
        "en": "Confidence {conf:.2f} below 0.50 - plan REJECTED, safe fallback only",
    },
    "fortress.evidence_gap_reason": {
        "uz": "DALIL YO'Q: dalil manbalari topilmadi (jarima -{penalty:.0f}). "
        "Reja faqat LLM ma'lumotlariga tayanadi — shifokor ko'rib chiqishi shart.",
        "ru": "ПРОБЕЛ ДОКАЗАТЕЛЬСТВ: источники не найдены (штраф -{penalty:.0f}). "
        "План полагается только на знания LLM — обязателен пересмотр врача.",
        "en": "EVIDENCE GAP: No evidence sources found (penalty -{penalty:.0f}). "
        "Plan relies on LLM training knowledge only — mandatory physician review.",
    },
    "fortress.evidence_retrieval_failed_reason": {
        "uz": "DALILNI OLISH IMKONSIZ: PubMed qidiruv xato berdi (jarima -{penalty:.0f}). "
        "Dalil tasdiqlanmadi — dalil yo'q bilan teng emas.",
        "ru": "СБОЙ ИЗВЛЕЧЕНИЯ ДОКАЗАТЕЛЬСТВ: PubMed вернул ошибку (штраф -{penalty:.0f}). "
        "Доказательства не проверены — не то же самое, что отсутствие.",
        "en": "EVIDENCE RETRIEVAL FAILED: PubMed search errored (penalty -{penalty:.0f}). "
        "Could not verify evidence — not same as no evidence.",
    },
    "fortress.tier4_reason": {
        "uz": "Tier {tier}: faqat shifokor uchun qoralama. Bemorga avtomatik yuborilmaydi.",
        "ru": "Уровень {tier}: черновик только для врача. Автоматическая доставка пациенту запрещена.",
        "en": "Tier {tier}: Doctor-only draft. NEVER auto-deliver to patient.",
    },
    "fortress.tier3_reason": {
        "uz": "Tier 3 (Ekspert konsensus): Bemorga yuborishdan oldin shifokor ko'rib chiqishi shart.",
        "ru": "Уровень 3 (Экспертный консенсус): перед передачей пациенту требуется пересмотр врача.",
        "en": "Tier 3 (Expert Consensus): Requires doctor review before patient delivery.",
    },
    "fortress.score_below_threshold": {
        "uz": "Fortress bahosi {score:.0f}/100 — {threshold} ostida",
        "ru": "Оценка Fortress {score:.0f}/100 — ниже {threshold}",
        "en": "Fortress score {score:.0f}/100 below {threshold}",
    },
    # ----------------------------------------------------------------
    # FIREWALL — auto-injection notices
    # ----------------------------------------------------------------
    "firewall.red_flags_injected": {
        "uz": "Muhim xavfsizlik belgilaridan {count} tasi avtomatik qo'shildi: {items}",
        "ru": "Автоматически добавлено {count} обязательных красных флагов: {items}",
        "en": "Auto-injected {count} missing essential red flags: {items}",
    },
    "firewall.dose_sets_clamped": {
        "uz": "Mashq '{ex_id}': {orig} ta sets xavfsiz chegaragacha ({max_v}) qisqartirildi",
        "ru": "Упражнение '{ex_id}': {orig} подходов уменьшено до безопасного предела ({max_v})",
        "en": "Exercise '{ex_id}': {orig} sets clamped to max {max_v}",
    },
    "firewall.dose_reps_clamped": {
        "uz": "Mashq '{ex_id}': {orig} ta takrorlash xavfsiz chegaragacha ({max_v}) qisqartirildi",
        "ru": "Упражнение '{ex_id}': {orig} повторений уменьшено до безопасного предела ({max_v})",
        "en": "Exercise '{ex_id}': {orig} reps clamped to max {max_v}",
    },
    "firewall.dose_hold_clamped": {
        "uz": "Mashq '{ex_id}': {orig}s ushlash vaqti {max_v}s gacha qisqartirildi",
        "ru": "Упражнение '{ex_id}': удержание {orig}с уменьшено до {max_v}с",
        "en": "Exercise '{ex_id}': {orig}s hold clamped to max {max_v}s",
    },
    # ----------------------------------------------------------------
    # SAFETY GATE — restrictions and escalations
    # ----------------------------------------------------------------
    "safety.restrict_low_intensity_only": {
        "uz": "Faqat past intensivlikdagi nazorat ostidagi mashqlarga ruxsat beriladi",
        "ru": "Разрешены только низкоинтенсивные упражнения под наблюдением",
        "en": "Only low-intensity supervised exercises permitted",
    },
    "safety.restrict_clinician_review_required": {
        "uz": "Rejani topshirishdan oldin shifokor tomonidan ko'rib chiqilishi shart",
        "ru": "Перед выдачей плана требуется пересмотр врачом",
        "en": "Clinician review required before plan delivery",
    },
    "safety.restrict_cardiac_monitoring": {
        "uz": "Mashq vaqtida yurak monitoringi tavsiya etiladi",
        "ru": "Во время занятий рекомендован кардиомониторинг",
        "en": "Cardiac monitoring recommended during sessions",
    },
    "safety.restrict_session_duration_15_20": {
        "uz": "Seans davomiyligini 15-20 daqiqagacha cheklang",
        "ru": "Ограничьте длительность сессии 15–20 минутами",
        "en": "Limit session duration to 15-20 minutes",
    },
    "safety.restrict_avoid_high_impact": {
        "uz": "Barcha yuqori zarbali va og'ir rezistiv mashqlardan saqlaning",
        "ru": "Избегайте всех ударных и тяжёлых резистентных упражнений",
        "en": "Avoid all high-impact and resistance-heavy exercises",
    },
    "safety.hard_restrict_minimal_module_only": {
        "uz": "HARD_RESTRICT: faqat minimal xavfsiz modul mashqlariga ruxsat beriladi",
        "ru": "HARD_RESTRICT: разрешены только упражнения минимального безопасного модуля",
        "en": "HARD_RESTRICT: Only minimal safe module exercises permitted",
    },
    "safety.hard_restrict_clinician_approval": {
        "uz": "Rejani bemorga yuborishdan OLDIN shifokor tasdiqlashi SHART",
        "ru": "Врач ДОЛЖЕН одобрить план ДО передачи пациенту",
        "en": "Clinician must approve plan BEFORE delivery to patient",
    },
}


def t(code: str, language: str = "uz", **kwargs: Any) -> str:
    """Translate a message code into the target language.

    Fail-open semantics:
      * unknown `code`        -> return the code string (visible bug)
      * missing `language`    -> fall back to 'uz' then 'en'
      * `.format` KeyError    -> return the raw template
    """
    entry = MESSAGES.get(code)
    if not entry:
        return code

    template = entry.get(language) or entry.get("uz") or entry.get("en") or code
    if not kwargs:
        return template
    try:
        return template.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        return template
