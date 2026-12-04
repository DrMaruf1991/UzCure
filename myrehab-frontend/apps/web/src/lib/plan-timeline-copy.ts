import type { LanguageCode } from "@/lib/i18n";
import { counter, type CountFn } from "@/lib/i18n/counted";

/** Presentation copy only. Bounds come from the existing plan edit contract.
    Counted phrases are counted messages (lib/i18n/counted.ts, root CG). */
export const PLAN_TIMELINE_COPY = {
  en: { body: "Confirm the programme length. For multiple phases, review each exact day count separately; confirming does not round phase lengths to weeks.", phaseDays: "Phase {n}, days", totalDays: counter("en", { one: "Phase total: {n} day", other: "Phase total: {n} days" }), daysLabel: "Length, days", invalidDays: "Enter whole days from 1 to 3650.", invalidWeeks: "Enter whole weeks from 1 to 52.", daySpan: counter("en", { one: "{n} day", other: "{n} days" }), weekSpan: counter("en", { one: "{n} week", other: "{n} weeks" }) },
  ru: { body: "Подтвердите длительность программы. Если фаз несколько, проверьте точное число дней каждой фазы отдельно: подтверждение не округляет длительность фаз до недель.", phaseDays: "Фаза {n}, дни", totalDays: counter("ru", { one: "Всего по фазам: {n} дн.", few: "Всего по фазам: {n} дн.", many: "Всего по фазам: {n} дн.", other: "Всего по фазам: {n} дн." }), daysLabel: "Длительность, дни", invalidDays: "Введите целое число дней от 1 до 3650.", invalidWeeks: "Введите целое число недель от 1 до 52.", daySpan: counter("ru", { one: "{n} дн.", few: "{n} дн.", many: "{n} дн.", other: "{n} дн." }), weekSpan: counter("ru", { one: "{n} нед.", few: "{n} нед.", many: "{n} нед.", other: "{n} нед." }) },
  uz: { body: "Dastur davomiyligini tasdiqlang. Bir nechta bosqich boʻlsa, har birining aniq kun sonini alohida tekshiring: tasdiqlash bosqichlarni haftalarga yaxlitlamaydi.", phaseDays: "{n}-bosqich, kunlar", totalDays: counter("uz", { one: "Bosqichlar jami: {n} kun", other: "Bosqichlar jami: {n} kun" }), daysLabel: "Davomiylik, kunlar", invalidDays: "1 dan 3650 gacha butun kun sonini kiriting.", invalidWeeks: "1 dan 52 gacha butun hafta sonini kiriting.", daySpan: counter("uz", { one: "{n} kun", other: "{n} kun" }), weekSpan: counter("uz", { one: "{n} hafta", other: "{n} hafta" }) },
  "uz-Cyrl": { body: "Дастур давомийлигини тасдиқланг. Бир нечта босқич бўлса, ҳар бирининг аниқ кун сонини алоҳида текширинг: тасдиқлаш босқичларни ҳафталарга яхлитламайди.", phaseDays: "{n}-босқич, кунлар", totalDays: counter("uz-Cyrl", { one: "Босқичлар жами: {n} кун", other: "Босқичлар жами: {n} кун" }), daysLabel: "Давомийлик, кунлар", invalidDays: "1 дан 3650 гача бутун кун сонини киритинг.", invalidWeeks: "1 дан 52 гача бутун ҳафта сонини киритинг.", daySpan: counter("uz-Cyrl", { one: "{n} кун", other: "{n} кун" }), weekSpan: counter("uz-Cyrl", { one: "{n} ҳафта", other: "{n} ҳафта" }) },
} satisfies Record<LanguageCode, { body: string; phaseDays: string; totalDays: CountFn; daysLabel: string; invalidDays: string; invalidWeeks: string; daySpan: CountFn; weekSpan: CountFn }>;

/* A phase's length is plan text, so it is written in the PLAN's language
   (plan-timeline-confirm and plan-phase-actions both write it). */
const inPlanLanguage = (language: string) => PLAN_TIMELINE_COPY[language as LanguageCode] ?? PLAN_TIMELINE_COPY.en;
export function timelineDayLabel(days: number, language: string): string {
  return inPlanLanguage(language).daySpan(days);
}
export function timelineWeekLabel(weeks: number, language: string): string {
  return inPlanLanguage(language).weekSpan(weeks);
}
