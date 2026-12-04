import type { LanguageCode } from "@/lib/i18n";

/**
 * The family-doctor workspace (components/uz/gp/*), rebuilt on the workbench
 * grammar: the few words its new layout adds. Everything these screens
 * already said keeps its corpus key or its gp-clinic-copy entry.
 */
export type GpUiCopy = {
  /** Footer of a paged list: "1–10 of 23". */
  range: string;
  /** A share of the list: "12 of 19". */
  countOfTotal: string;
  byState: string;
  byStateHint: string;
  contactHint: string;
  acknowledgedCount: string;
  contactedCount: string;
};

export const gpUiCopy: Record<LanguageCode, GpUiCopy> = {
  en: {
    range: "{from}–{to} of {total}",
    countOfTotal: "{count} of {total}",
    byState: "By handover state",
    byStateHint: "Patients on this list, counted by their recorded state",
    contactHint: "Patients on this list this practice has acknowledged and reached",
    acknowledgedCount: "Acknowledged by this practice",
    contactedCount: "First contact recorded",
  },
  uz: {
    range: "{from}–{to} / {total}",
    countOfTotal: "{count} / {total}",
    byState: "Topshirish holati boʻyicha",
    byStateHint: "Ushbu roʻyxatdagi bemorlar, qayd etilgan holati boʻyicha",
    contactHint: "Ushbu roʻyxatdagi bemorlardan amaliyot tasdiqlagan va bogʻlangan bemorlar",
    acknowledgedCount: "Amaliyot tomonidan tasdiqlangan",
    contactedCount: "Birinchi aloqa qayd etilgan",
  },
  ru: {
    range: "{from}–{to} из {total}",
    countOfTotal: "{count} из {total}",
    byState: "По статусу передачи",
    byStateHint: "Пациенты этого списка по зафиксированному статусу",
    contactHint: "Пациенты этого списка, которых практика подтвердила и с кем связалась",
    acknowledgedCount: "Подтверждены практикой",
    contactedCount: "Первый контакт зафиксирован",
  },
  "uz-Cyrl": {
    range: "{from}–{to} / {total}",
    countOfTotal: "{count} / {total}",
    byState: "Топшириш ҳолати бўйича",
    byStateHint: "Ушбу рўйхатдаги беморлар, қайд этилган ҳолати бўйича",
    contactHint: "Ушбу рўйхатдаги беморлардан амалиёт тасдиқлаган ва боғланган беморлар",
    acknowledgedCount: "Амалиёт томонидан тасдиқланган",
    contactedCount: "Биринчи алоқа қайд этилган",
  },
};
