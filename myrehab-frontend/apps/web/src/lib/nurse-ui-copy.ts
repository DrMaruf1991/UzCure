import type { LanguageCode } from "@/lib/i18n";

/**
 * Words the rebuilt nurse workspace says (components/nurse-*-gate.tsx) that
 * neither the corpus nor community-care-copy.ts already hold. Everything the
 * pages said before keeps its old key; community-care-copy.ts is shared with
 * the caregiver pages and stays as it is.
 */
export type NurseUiCopy = {
  /** The server's `high` priority, said as a phrase inside a meta line. */
  highPriority: string;
  /** Footer range of a paginated list: "11–20 of 23". */
  range: string;
  /** The home-visits list card: every visit the API scopes to this nurse. */
  allVisits: string;
  /** Accessible name of a list filter. */
  filterLabel: string;
  /** Group title over the day's visits counted by server status. */
  byStatus: string;
  /** Footer line under the day's schedule: flagged rows are the service's. */
  scheduleFootnote: string;
  /** Footer line under the alert feed: order is the server's severity. */
  alertsFootnote: string;
};

export const nurseUiCopy: Record<LanguageCode, NurseUiCopy> = {
  en: {
    highPriority: "High priority",
    range: "{from}–{to} of {total}",
    allVisits: "All assigned visits",
    filterLabel: "Filter",
    byStatus: "By status",
    scheduleFootnote: "Flags on a visit are raised by the clinical service, not by this screen.",
    alertsFootnote: "Most severe first; within one severity, in the order the service sent them.",
  },
  uz: {
    highPriority: "Yuqori ustuvorlik",
    range: "{total} tadan {from}–{to}",
    allVisits: "Barcha biriktirilgan tashriflar",
    filterLabel: "Saralash",
    byStatus: "Holat boʻyicha",
    scheduleFootnote: "Tashrifdagi belgilarni ushbu ekran emas, klinik xizmat qoʻyadi.",
    alertsFootnote: "Eng jiddiylari birinchi; bir xil darajadagilar xizmat yuborgan tartibda.",
  },
  ru: {
    highPriority: "Высокий приоритет",
    range: "{from}–{to} из {total}",
    allVisits: "Все назначенные визиты",
    filterLabel: "Фильтр",
    byStatus: "По статусу",
    scheduleFootnote: "Отметки на визите ставит клинический сервис, а не этот экран.",
    alertsFootnote: "Сначала самые серьёзные; при одинаковом уровне — в порядке, в котором их прислал сервис.",
  },
  "uz-Cyrl": {
    highPriority: "Юқори устуворлик",
    range: "{total} тадан {from}–{to}",
    allVisits: "Барча бириктирилган ташрифлар",
    filterLabel: "Саралаш",
    byStatus: "Ҳолат бўйича",
    scheduleFootnote: "Ташрифдаги белгиларни ушбу экран эмас, клиник хизмат қўяди.",
    alertsFootnote: "Энг жиддийлари биринчи; бир хил даражадагилар хизмат юборган тартибда.",
  },
};
