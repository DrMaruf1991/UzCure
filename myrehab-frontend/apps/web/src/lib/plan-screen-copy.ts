import type { LanguageCode } from "@/lib/i18n";
import type { Counted } from "@/lib/i18n/counted";

/**
 * The generated-plan review screen ("step 3", PlanWorkspace): the words its
 * head, tabs, decision bar and prescription rows add. Every sentence the
 * screen already said keeps its own corpus key (`t("plan…")`); only what the
 * layout adds lives here, typed per language. A number and the words it
 * counts are one `Counted` message (lib/i18n/counted.ts, root CG): Uzbek keeps
 * the noun singular in every category, Russian has one/few/many/other.
 * Fields of the retired one-page layout (tiles, timeline, checklist, footer)
 * were removed with it (web r9).
 */
export type PlanScreenCopy = {
  /** The head's small label above the case title. */
  heroLabel: string;
  heroLabelApproved: string;
  /** The verdict's reason, in the overview facts. */
  tileVerdict: string;
  /** "12 wk": a duration in weeks, short. */
  weeksShort: Counted;
  /** "84 d": a duration in days, short (a plan stated only in days). */
  daysShort: Counted;
  /** One week of a phase ("Week 2"). */
  weekN: string;
  /** The tab list's accessible name. */
  navLabel: string;
  factAfterDischarge: string;
  /** The decision bar's own actions: they submit the decision's reject and approve forms. */
  rejectAction: string;
  approveAction: string;
  /** A row's contraindications, counted. */
  contra: Counted;
  exerciseFilter: string;
  /** Medication schedule: the doses across the day. */
  dosesTitle: string;
  /** Counted on the day's scheduled doses ({n}); {peak} and {time} name the busiest hour. */
  dosesSummary: Counted;
  dosesChartLabel: string;
  doseNotStated: string;
  clinicalNote: string;
};

export const PLAN_SCREEN_COPY: Record<LanguageCode, PlanScreenCopy> = {
  en: {
    heroLabel: "Doctor review · before sending to the patient",
    heroLabelApproved: "Approved plan record",
    tileVerdict: "Verdict",
    weeksShort: { one: "{n} wk", other: "{n} wk" },
    daysShort: { one: "{n} d", other: "{n} d" },
    weekN: "Week {n}",
    navLabel: "Plan sections",
    factAfterDischarge: "When to start after discharge",
    rejectAction: "Reject",
    approveAction: "Approve Rehabilitation Plan",
    contra: { one: "{n} contraindication", other: "{n} contraindications" },
    exerciseFilter: "Exercise view",
    dosesTitle: "Doses across the day",
    dosesSummary: { one: "{n} scheduled dose · {peak} of {n} falls at {time}", other: "{n} scheduled doses · {peak} of {n} fall at {time}" },
    dosesChartLabel: "Scheduled doses per hour",
    doseNotStated: "Dose not stated",
    clinicalNote: "Clinical note",
  },
  uz: {
    heroLabel: "Shifokor koʻrigi · bemorga yuborishdan oldin",
    heroLabelApproved: "Tasdiqlangan reja yozuvi",
    tileVerdict: "Xulosa",
    weeksShort: { one: "{n} hafta", other: "{n} hafta" },
    daysShort: { one: "{n} kun", other: "{n} kun" },
    weekN: "{n}-hafta",
    navLabel: "Reja boʻlimlari",
    factAfterDischarge: "Chiqarilgandan keyin qachon boshlash",
    rejectAction: "Rad etish",
    approveAction: "Reabilitatsiya rejasini tasdiqlash",
    contra: { one: "{n} ta qarshi koʻrsatma", other: "{n} ta qarshi koʻrsatma" },
    exerciseFilter: "Mashqlar koʻrinishi",
    dosesTitle: "Kun davomida dozalar",
    dosesSummary: { one: "{n} ta rejalashtirilgan doza · {n} tadan {peak} tasi {time} da", other: "{n} ta rejalashtirilgan doza · {n} tadan {peak} tasi {time} da" },
    dosesChartLabel: "Soatlar boʻyicha rejalashtirilgan dozalar",
    doseNotStated: "Doza koʻrsatilmagan",
    clinicalNote: "Klinik izoh",
  },
  ru: {
    heroLabel: "Проверка врачом · до отправки пациенту",
    heroLabelApproved: "Запись утверждённого плана",
    tileVerdict: "Заключение",
    weeksShort: { one: "{n} нед.", few: "{n} нед.", many: "{n} нед.", other: "{n} нед." },
    daysShort: { one: "{n} дн.", few: "{n} дн.", many: "{n} дн.", other: "{n} дн." },
    weekN: "Неделя {n}",
    navLabel: "Разделы плана",
    factAfterDischarge: "Когда начинать после выписки",
    rejectAction: "Отклонить",
    approveAction: "Утвердить план реабилитации",
    contra: { one: "противопоказаний: {n}", few: "противопоказаний: {n}", many: "противопоказаний: {n}", other: "противопоказаний: {n}" },
    exerciseFilter: "Вид упражнений",
    dosesTitle: "Приёмы в течение дня",
    dosesSummary: { one: "Запланировано приёмов: {n} · {peak} из {n} в {time}", few: "Запланировано приёмов: {n} · {peak} из {n} в {time}", many: "Запланировано приёмов: {n} · {peak} из {n} в {time}", other: "Запланировано приёмов: {n} · {peak} из {n} в {time}" },
    dosesChartLabel: "Запланированные приёмы по часам",
    doseNotStated: "Доза не указана",
    clinicalNote: "Клиническая заметка",
  },
  "uz-Cyrl": {
    heroLabel: "Шифокор кўриги · беморга юборишдан олдин",
    heroLabelApproved: "Тасдиқланган режа ёзуви",
    tileVerdict: "Хулоса",
    weeksShort: { one: "{n} ҳафта", other: "{n} ҳафта" },
    daysShort: { one: "{n} кун", other: "{n} кун" },
    weekN: "{n}-ҳафта",
    navLabel: "Режа бўлимлари",
    factAfterDischarge: "Чиқарилгандан кейин қачон бошлаш",
    rejectAction: "Рад этиш",
    approveAction: "Реабилитация режасини тасдиқлаш",
    contra: { one: "{n} та қарши кўрсатма", other: "{n} та қарши кўрсатма" },
    exerciseFilter: "Машқлар кўриниши",
    dosesTitle: "Кун давомида дозалар",
    dosesSummary: { one: "{n} та режалаштирилган доза · {n} тадан {peak} таси {time} да", other: "{n} та режалаштирилган доза · {n} тадан {peak} таси {time} да" },
    dosesChartLabel: "Соатлар бўйича режалаштирилган дозалар",
    doseNotStated: "Доза кўрсатилмаган",
    clinicalNote: "Клиник изоҳ",
  },
};
