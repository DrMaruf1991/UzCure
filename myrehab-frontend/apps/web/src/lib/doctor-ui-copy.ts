import type { LanguageCode } from "@/lib/i18n";

/**
 * Words the doctor workspace adds in the workbench rebuild (round 4): list
 * footers, the Monitoring safety-flag card, region titles and the few labels
 * a new layout needs. Everything these pages already said keeps its corpus
 * key or its existing copy table. Keyed by LanguageCode, so a missing
 * translation is a type error.
 */
export type DoctorUiCopy = {
  /** A list footer's range: "1–10 of 42". */
  range: string;
  /** Monitoring: the card that holds every task safety flag awaiting review. */
  flagsTitle: string;
  flagsDescription: string;
};

export const doctorUiCopy: Record<LanguageCode, DoctorUiCopy> = {
  en: {
    range: "{first}–{last} of {total}",
    flagsTitle: "Safety flags to review",
    flagsDescription: "Exercise sessions a patient stopped on a safety rule.",
  },
  uz: {
    range: "{first}–{last} / {total}",
    flagsTitle: "Koʻrib chiqiladigan xavfsizlik belgilari",
    flagsDescription: "Bemor xavfsizlik qoidasi boʻyicha toʻxtatgan mashgʻulotlar.",
  },
  ru: {
    range: "{first}–{last} из {total}",
    flagsTitle: "Метки безопасности на рассмотрение",
    flagsDescription: "Занятия, которые пациент остановил по правилу безопасности.",
  },
  "uz-Cyrl": {
    range: "{first}–{last} / {total}",
    flagsTitle: "Кўриб чиқиладиган хавфсизлик белгилари",
    flagsDescription: "Бемор хавфсизлик қоидаси бўйича тўхтатган машғулотлар.",
  },
};
