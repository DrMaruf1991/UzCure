import type { LanguageCode } from "@/lib/i18n";

/**
 * The system administrator's screens and the two clinic operations routes
 * (clinic-dashboard, clinic-reports) rebuilt on the workbench grammar: only
 * the words the rebuild added. Everything these screens already said keeps
 * its corpus key or its entry in admin-pages-copy.ts.
 *
 * `{from}`, `{to}`, `{total}` are filled with `fill()`.
 */
export type AdminUiCopy = {
  /** A list card's footer: which rows of how many are on screen. */
  rangeOf: string;
  /** The clinic dashboard's side card: where each figure is acted on. */
  quickLinksTitle: string;
  quickLinksDescription: string;
  /** The clinic dashboard's breakdown card. */
  clinicOverviewTitle: string;
  /** Under the "accounts by role" breakdown. */
  manageAccounts: string;
  /** Under the clinic's patient-assignment breakdown. */
  openPatients: string;
  /** Under the clinic's doctor-verification breakdown. */
  openDoctors: string;
};

export const adminUiCopy: Record<LanguageCode, AdminUiCopy> = {
  en: {
    rangeOf: "{from}–{to} of {total}",
    quickLinksTitle: "Quick links",
    quickLinksDescription: "Where each figure is acted on",
    clinicOverviewTitle: "Patients and doctors",
    manageAccounts: "Manage accounts",
    openPatients: "Open the patient list",
    openDoctors: "Open the doctor list",
  },
  uz: {
    rangeOf: "{total} tadan {from}–{to}",
    quickLinksTitle: "Tezkor havolalar",
    quickLinksDescription: "Har bir koʻrsatkich qayerda hal qilinadi",
    clinicOverviewTitle: "Bemorlar va shifokorlar",
    manageAccounts: "Hisoblarni boshqarish",
    openPatients: "Bemorlar roʻyxatini ochish",
    openDoctors: "Shifokorlar roʻyxatini ochish",
  },
  ru: {
    rangeOf: "{from}–{to} из {total}",
    quickLinksTitle: "Быстрые ссылки",
    quickLinksDescription: "Где решается каждый показатель",
    clinicOverviewTitle: "Пациенты и врачи",
    manageAccounts: "Управлять учётными записями",
    openPatients: "Открыть список пациентов",
    openDoctors: "Открыть список врачей",
  },
  "uz-Cyrl": {
    rangeOf: "{total} тадан {from}–{to}",
    quickLinksTitle: "Тезкор ҳаволалар",
    quickLinksDescription: "Ҳар бир кўрсаткич қаерда ҳал қилинади",
    clinicOverviewTitle: "Беморлар ва шифокорлар",
    manageAccounts: "Ҳисобларни бошқариш",
    openPatients: "Беморлар рўйхатини очиш",
    openDoctors: "Шифокорлар рўйхатини очиш",
  },
};
