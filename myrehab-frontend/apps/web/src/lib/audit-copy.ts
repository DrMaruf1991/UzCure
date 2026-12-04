import type { LanguageCode } from "@/lib/i18n";
import { counter, type CountFn } from "@/lib/i18n/counted";

/**
 * The doctor Audit page (doctor-audit-page.tsx and its clinical, finance and
 * earnings parts): the words the redesigned page added. Everything the page
 * already said keeps its own corpus key (adt*, earn*).
 */
export type AuditCopy = {
  /** Accessible name of the period presets. */
  periodLabel: string;
  preset7: string;
  /** The server's default range: the last 30 clinic days. */
  preset30: string;
  preset90: string;
  presetCustom: string;
  /** Accessible name of the action-kind filter above the activity table. */
  filterLabel: string;
  filterAll: string;
  filterPlans: string;
  filterDecisions: string;
  filterAssignments: string;
  filterConsults: string;
  /** Under the filter when the period has more than one page. */
  filterScope: CountFn;
  filterNone: string;
  outcomesTitle: string;
  outcomeSucceeded: string;
  outcomeHeld: string;
  outcomeFailed: string;
  outcomeCancelled: string;
  outcomeInProgress: string;
  outcomeOther: string;
  outcomesNone: string;
  patientsTitle: string;
  patientActions: string;
  openChart: string;
  patientsNone: string;
  chartDaily: string;
  chartWeekly: string;
  chartNote: string;
  chartAria: CountFn;
  chartPeak: string;
  chartEmpty: string;
  policyTitle: string;
  rows: CountFn;
  /* Added with the full-width Align UI layout (2026-09-28). */
  /** The page-level export: a button on the clinical tab, a menu on the finance tab. */
  exportLabel: string;
  exportActivity: string;
  exportPeriods: string;
  exportLedger: string;
  /** Beside the answered period; {tz} is the clinic's time zone. */
  rangeZone: string;
  searchLabel: string;
  searchPlaceholder: string;
  searchNone: string;
  searchClear: string;
  allPatients: string;
  capPeriod: string;
  capNow: string;
  capCompleted: string;
  capAssigned: string;
  capBasis: string;
  capShare: string;
  capReversed: string;
  capClosing: string;
  capAttributed: string;
  capEligible: string;
  capPayout: string;
  capSubscriptions: string;
  capExcluded: string;
  capCalculated: string;
  outcomesCentre: string;
  emptyActivityBody: string;
  widenPeriod: string;
  resetRange: string;
  moneyEmptyBody: string;
  earningsEmptyBody: string;
  rowsNeedingAction: string;
  chartLegend: string;
};

export const auditCopy: Record<LanguageCode, AuditCopy> = {
  en: {
    periodLabel: "Period",
    preset7: "7 days",
    preset30: "30 days",
    preset90: "90 days",
    presetCustom: "Custom",
    filterLabel: "Show actions",
    filterAll: "All",
    filterPlans: "Plans",
    filterDecisions: "Phase decisions",
    filterAssignments: "Assignments",
    filterConsults: "Consultations",
    filterScope: counter("en", { one: "The filter applies to the {n} action on this page; the period holds {total}.", other: "The filter applies to the {n} actions on this page; the period holds {total}." }),
    filterNone: "No action of this kind on this page.",
    outcomesTitle: "Plan generation outcomes",
    outcomeSucceeded: "Finished",
    outcomeHeld: "Held for review",
    outcomeFailed: "Failed",
    outcomeCancelled: "Cancelled",
    outcomeInProgress: "In progress",
    outcomeOther: "Other",
    outcomesNone: "No plan was generated in this period.",
    patientsTitle: "Patients on this page",
    patientActions: "Actions: {count} · last {date}",
    openChart: "Open chart",
    patientsNone: "No patient is named on this page.",
    chartDaily: "Earned share by day",
    chartWeekly: "Earned share by week",
    chartNote: "Bars are drawn to scale from the ledger's amounts. The table below lists every figure exactly as recorded.",
    chartAria: counter("en", { one: "{title}: {n} period. Every figure is listed in the table below.", other: "{title}: {n} periods. Every figure is listed in the table below." }),
    chartPeak: "Highest: {amount}",
    chartEmpty: "No money was recorded in this period.",
    policyTitle: "Your share",
    rows: counter("en", { one: "{n} row", other: "{n} rows" }),
    exportLabel: "Export",
    exportActivity: "Activity history (CSV)",
    exportPeriods: "By period (CSV)",
    exportLedger: "Ledger rows (CSV)",
    rangeZone: "Times in {tz}",
    searchLabel: "Search this page",
    searchPlaceholder: "Patient, action or status",
    searchNone: "Nothing on this page matches “{query}”.",
    searchClear: "Clear search",
    allPatients: "All patients",
    capPeriod: "In this period",
    capNow: "Right now",
    capCompleted: "Completed in this period",
    capAssigned: "Assigned to you in this period",
    capBasis: "Revenue your share is based on",
    capShare: "Your share, as recorded",
    capReversed: "Refunds and chargebacks",
    capClosing: "Opening + earned − reversed",
    capAttributed: "All ledger rows",
    capEligible: "Subscription revenue",
    capPayout: "Before any payout",
    capSubscriptions: "Active and assigned to you",
    capExcluded: "Not counted towards your share",
    capCalculated: "Ledger recalculation",
    outcomesCentre: "generated",
    emptyActivityBody: "Plans, approvals, phase decisions, assignments and consultations appear here as soon as they are recorded.",
    widenPeriod: "Show 90 days",
    resetRange: "Show the last 30 days",
    moneyEmptyBody: "Earned shares appear here once a patient’s subscription payment is attributed to you.",
    earningsEmptyBody: "The ledger starts once one of your patients pays for a subscription in this clinic.",
    rowsNeedingAction: "Rows needing action",
    chartLegend: "Legend",
  },
  uz: {
    periodLabel: "Davr",
    preset7: "7 kun",
    preset30: "30 kun",
    preset90: "90 kun",
    presetCustom: "Boshqa",
    filterLabel: "Harakatlarni koʻrsatish",
    filterAll: "Hammasi",
    filterPlans: "Rejalar",
    filterDecisions: "Bosqich qarorlari",
    filterAssignments: "Tayinlashlar",
    filterConsults: "Konsultatsiyalar",
    filterScope: counter("uz", { one: "Filtr shu sahifadagi {n} ta harakatga qoʻllanadi; davrda jami {total} ta.", other: "Filtr shu sahifadagi {n} ta harakatga qoʻllanadi; davrda jami {total} ta." }),
    filterNone: "Bu sahifada bunday harakat yoʻq.",
    outcomesTitle: "Reja yaratish natijalari",
    outcomeSucceeded: "Tugallangan",
    outcomeHeld: "Koʻrib chiqishda",
    outcomeFailed: "Muvaffaqiyatsiz",
    outcomeCancelled: "Bekor qilingan",
    outcomeInProgress: "Jarayonda",
    outcomeOther: "Boshqa",
    outcomesNone: "Bu davrda reja yaratilmagan.",
    patientsTitle: "Shu sahifadagi bemorlar",
    patientActions: "Harakatlar: {count} · oxirgisi {date}",
    openChart: "Kartani ochish",
    patientsNone: "Bu sahifada bemor koʻrsatilmagan.",
    chartDaily: "Kunlik hisoblangan ulush",
    chartWeekly: "Haftalik hisoblangan ulush",
    chartNote: "Ustunlar reyestr summalariga mos masshtabda chizilgan. Quyidagi jadvalda har bir summa qayd etilganidek koʻrsatiladi.",
    chartAria: counter("uz", { one: "{title}: {n} ta davr. Har bir summa quyidagi jadvalda keltirilgan.", other: "{title}: {n} ta davr. Har bir summa quyidagi jadvalda keltirilgan." }),
    chartPeak: "Eng yuqori: {amount}",
    chartEmpty: "Bu davrda hech qanday summa qayd etilmagan.",
    policyTitle: "Sizning ulushingiz",
    rows: counter("uz", { one: "{n} ta yozuv", other: "{n} ta yozuv" }),
    exportLabel: "Yuklab olish",
    exportActivity: "Faoliyat tarixi (CSV)",
    exportPeriods: "Davrlar boʻyicha (CSV)",
    exportLedger: "Reyestr yozuvlari (CSV)",
    rangeZone: "Vaqt: {tz}",
    searchLabel: "Shu sahifadan qidirish",
    searchPlaceholder: "Bemor, harakat yoki holat",
    searchNone: "Bu sahifada “{query}” boʻyicha hech narsa topilmadi.",
    searchClear: "Qidiruvni tozalash",
    allPatients: "Barcha bemorlar",
    capPeriod: "Shu davrda",
    capNow: "Hozirgi holat",
    capCompleted: "Shu davrda yakunlangan",
    capAssigned: "Shu davrda sizga biriktirilgan",
    capBasis: "Ulushingiz hisoblangan tushum",
    capShare: "Reyestrdagi ulushingiz",
    capReversed: "Qaytarish va chargeback",
    capClosing: "Boshlangʻich + hisoblangan − qaytarilgan",
    capAttributed: "Barcha reyestr yozuvlari",
    capEligible: "Obuna tushumi",
    capPayout: "Toʻlovdan oldin",
    capSubscriptions: "Faol va sizga biriktirilgan",
    capExcluded: "Ulushingizga hisoblanmaydi",
    capCalculated: "Reyestr qayta hisoblangan",
    outcomesCentre: "yaratilgan",
    emptyActivityBody: "Rejalar, tasdiqlashlar, bosqich qarorlari, tayinlashlar va konsultatsiyalar qayd etilishi bilan shu yerda chiqadi.",
    widenPeriod: "90 kunni koʻrsatish",
    resetRange: "Oxirgi 30 kunni koʻrsatish",
    moneyEmptyBody: "Bemor obunasi toʻlovi sizga biriktirilgach, hisoblangan ulush shu yerda chiqadi.",
    earningsEmptyBody: "Reyestr shu klinikadagi bemoringiz obuna uchun toʻlov qilganda boshlanadi.",
    rowsNeedingAction: "Chora talab qiladigan yozuvlar",
    chartLegend: "Belgilar",
  },
  ru: {
    periodLabel: "Период",
    preset7: "7 дней",
    preset30: "30 дней",
    preset90: "90 дней",
    presetCustom: "Другой",
    filterLabel: "Показать действия",
    filterAll: "Все",
    filterPlans: "Планы",
    filterDecisions: "Решения по фазам",
    filterAssignments: "Назначения",
    filterConsults: "Консультации",
    filterScope: counter("ru", { one: "Фильтр применяется к {n} действию на этой странице; всего за период — {total}.", few: "Фильтр применяется к {n} действиям на этой странице; всего за период — {total}.", many: "Фильтр применяется к {n} действиям на этой странице; всего за период — {total}.", other: "Фильтр применяется к {n} действия на этой странице; всего за период — {total}." }),
    filterNone: "На этой странице нет действий этого вида.",
    outcomesTitle: "Итоги генерации планов",
    outcomeSucceeded: "Завершено",
    outcomeHeld: "На проверке",
    outcomeFailed: "С ошибкой",
    outcomeCancelled: "Отменено",
    outcomeInProgress: "В процессе",
    outcomeOther: "Другое",
    outcomesNone: "За этот период планы не создавались.",
    patientsTitle: "Пациенты на этой странице",
    patientActions: "Действий: {count} · последнее {date}",
    openChart: "Открыть карту",
    patientsNone: "На этой странице пациенты не указаны.",
    chartDaily: "Начисленная доля по дням",
    chartWeekly: "Начисленная доля по неделям",
    chartNote: "Столбцы построены в масштабе по суммам реестра. В таблице ниже каждая сумма показана так, как она записана.",
    chartAria: counter("ru", { one: "{title}: периодов — {n}. Каждая сумма приведена в таблице ниже.", few: "{title}: периодов — {n}. Каждая сумма приведена в таблице ниже.", many: "{title}: периодов — {n}. Каждая сумма приведена в таблице ниже.", other: "{title}: периодов — {n}. Каждая сумма приведена в таблице ниже." }),
    chartPeak: "Максимум: {amount}",
    chartEmpty: "За этот период суммы не записаны.",
    policyTitle: "Ваша доля",
    rows: counter("ru", { one: "Записей: {n}", few: "Записей: {n}", many: "Записей: {n}", other: "Записей: {n}" }),
    exportLabel: "Экспорт",
    exportActivity: "История действий (CSV)",
    exportPeriods: "По периодам (CSV)",
    exportLedger: "Записи реестра (CSV)",
    rangeZone: "Время: {tz}",
    searchLabel: "Поиск на этой странице",
    searchPlaceholder: "Пациент, действие или статус",
    searchNone: "На этой странице ничего не найдено по запросу «{query}».",
    searchClear: "Очистить поиск",
    allPatients: "Все пациенты",
    capPeriod: "За период",
    capNow: "На сейчас",
    capCompleted: "Завершено за период",
    capAssigned: "Назначены вам за период",
    capBasis: "Выручка, от которой считается доля",
    capShare: "Ваша доля по реестру",
    capReversed: "Возвраты и чарджбэки",
    capClosing: "Начальный + начислено − возвращено",
    capAttributed: "Все записи реестра",
    capEligible: "Выручка от подписок",
    capPayout: "До выплаты",
    capSubscriptions: "Активные и закреплённые за вами",
    capExcluded: "Не входят в вашу долю",
    capCalculated: "Пересчёт реестра",
    outcomesCentre: "создано",
    emptyActivityBody: "Планы, одобрения, решения по фазам, назначения и консультации появятся здесь, как только будут записаны.",
    widenPeriod: "Показать 90 дней",
    resetRange: "Показать последние 30 дней",
    moneyEmptyBody: "Начисленная доля появится здесь, когда платёж пациента за подписку будет отнесён к вам.",
    earningsEmptyBody: "Реестр начнётся, когда ваш пациент в этой клинике оплатит подписку.",
    rowsNeedingAction: "Записи, требующие действий",
    chartLegend: "Легенда",
  },
  "uz-Cyrl": {
    periodLabel: "Давр",
    preset7: "7 кун",
    preset30: "30 кун",
    preset90: "90 кун",
    presetCustom: "Бошқа",
    filterLabel: "Ҳаракатларни кўрсатиш",
    filterAll: "Ҳаммаси",
    filterPlans: "Режалар",
    filterDecisions: "Босқич қарорлари",
    filterAssignments: "Тайинлашлар",
    filterConsults: "Консультациялар",
    filterScope: counter("uz-Cyrl", { one: "Филтр шу саҳифадаги {n} та ҳаракатга қўлланади; даврда жами {total} та.", other: "Филтр шу саҳифадаги {n} та ҳаракатга қўлланади; даврда жами {total} та." }),
    filterNone: "Бу саҳифада бундай ҳаракат йўқ.",
    outcomesTitle: "Режа яратиш натижалари",
    outcomeSucceeded: "Тугалланган",
    outcomeHeld: "Кўриб чиқишда",
    outcomeFailed: "Муваффақиятсиз",
    outcomeCancelled: "Бекор қилинган",
    outcomeInProgress: "Жараёнда",
    outcomeOther: "Бошқа",
    outcomesNone: "Бу даврда режа яратилмаган.",
    patientsTitle: "Шу саҳифадаги беморлар",
    patientActions: "Ҳаракатлар: {count} · охиргиси {date}",
    openChart: "Картани очиш",
    patientsNone: "Бу саҳифада бемор кўрсатилмаган.",
    chartDaily: "Кунлик ҳисобланган улуш",
    chartWeekly: "Ҳафталик ҳисобланган улуш",
    chartNote: "Устунлар реестр суммаларига мос масштабда чизилган. Қуйидаги жадвалда ҳар бир сумма қайд этилганидек кўрсатилади.",
    chartAria: counter("uz-Cyrl", { one: "{title}: {n} та давр. Ҳар бир сумма қуйидаги жадвалда келтирилган.", other: "{title}: {n} та давр. Ҳар бир сумма қуйидаги жадвалда келтирилган." }),
    chartPeak: "Энг юқори: {amount}",
    chartEmpty: "Бу даврда ҳеч қандай сумма қайд этилмаган.",
    policyTitle: "Сизнинг улушингиз",
    rows: counter("uz-Cyrl", { one: "{n} та ёзув", other: "{n} та ёзув" }),
    exportLabel: "Юклаб олиш",
    exportActivity: "Фаолият тарихи (CSV)",
    exportPeriods: "Даврлар бўйича (CSV)",
    exportLedger: "Реестр ёзувлари (CSV)",
    rangeZone: "Вақт: {tz}",
    searchLabel: "Шу саҳифадан қидириш",
    searchPlaceholder: "Бемор, ҳаракат ёки ҳолат",
    searchNone: "Бу саҳифада “{query}” бўйича ҳеч нарса топилмади.",
    searchClear: "Қидирувни тозалаш",
    allPatients: "Барча беморлар",
    capPeriod: "Шу даврда",
    capNow: "Ҳозирги ҳолат",
    capCompleted: "Шу даврда якунланган",
    capAssigned: "Шу даврда сизга бириктирилган",
    capBasis: "Улушингиз ҳисобланган тушум",
    capShare: "Реестрдаги улушингиз",
    capReversed: "Қайтариш ва чарджбэк",
    capClosing: "Бошланғич + ҳисобланган − қайтарилган",
    capAttributed: "Барча реестр ёзувлари",
    capEligible: "Обуна тушуми",
    capPayout: "Тўловдан олдин",
    capSubscriptions: "Фаол ва сизга бириктирилган",
    capExcluded: "Улушингизга ҳисобланмайди",
    capCalculated: "Реестр қайта ҳисобланган",
    outcomesCentre: "яратилган",
    emptyActivityBody: "Режалар, тасдиқлашлар, босқич қарорлари, тайинлашлар ва консультациялар қайд этилиши билан шу ерда чиқади.",
    widenPeriod: "90 кунни кўрсатиш",
    resetRange: "Охирги 30 кунни кўрсатиш",
    moneyEmptyBody: "Бемор обунаси тўлови сизга бириктирилгач, ҳисобланган улуш шу ерда чиқади.",
    earningsEmptyBody: "Реестр шу клиникадаги беморингиз обуна учун тўлов қилганда бошланади.",
    rowsNeedingAction: "Чора талаб қиладиган ёзувлар",
    chartLegend: "Белгилар",
  },
};
