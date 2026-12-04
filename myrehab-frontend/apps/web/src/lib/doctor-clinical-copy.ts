import type { LanguageCode } from "@/lib/i18n";

/**
 * Words the doctor's Patients list and Monitoring pages add in the Align UI
 * rebuild: stat-card hints, a filter's "all" option, pager names. Everything
 * these pages already said keeps its corpus key or its component copy. Keyed by
 * LanguageCode, so a missing translation is a type error.
 */
export type DoctorClinicalCopy = {
  patients: {
    /** Hint under each assignment-role count. */
    roleHint: string;
    /** Accessible name of the roster's pager. */
    pagesLabel: string;
  };
  monitoring: {
    assignedHint: string;
    urgentHint: string;
    /** Alerts and labs are summed over every row the service returned. */
    sumHint: string;
    noPlan: string;
    noPlanHint: string;
    priorityAll: string;
  };
};

export const doctorClinicalCopy: Record<LanguageCode, DoctorClinicalCopy> = {
  en: {
    patients: {
      roleHint: "By assignment role",
      pagesLabel: "Assigned patient list pages",
    },
    monitoring: {
      assignedHint: "In your monitoring workload",
      urgentHint: "Review these first",
      sumHint: "Summed across all patients",
      noPlan: "Without an active plan",
      noPlanHint: "Of your assigned patients",
      priorityAll: "All priorities",
    },
  },
  uz: {
    patients: {
      roleHint: "Tayinlov roli boʻyicha",
      pagesLabel: "Tayinlangan bemorlar roʻyxati sahifalari",
    },
    monitoring: {
      assignedHint: "Kuzatuvingizdagi bemorlar",
      urgentHint: "Avval shularni koʻrib chiqing",
      sumHint: "Barcha bemorlar boʻyicha jami",
      noPlan: "Faol rejasi yoʻq",
      noPlanHint: "Tayinlangan bemorlaringizdan",
      priorityAll: "Barcha ustuvorliklar",
    },
  },
  ru: {
    patients: {
      roleHint: "По роли в назначении",
      pagesLabel: "Страницы списка назначенных пациентов",
    },
    monitoring: {
      assignedHint: "Под вашим наблюдением",
      urgentHint: "Рассмотрите их первыми",
      sumHint: "Сумма по всем пациентам",
      noPlan: "Без активного плана",
      noPlanHint: "Из ваших назначенных пациентов",
      priorityAll: "Все приоритеты",
    },
  },
  "uz-Cyrl": {
    patients: {
      roleHint: "Тайинлов роли бўйича",
      pagesLabel: "Тайинланган беморлар рўйхати саҳифалари",
    },
    monitoring: {
      assignedHint: "Кузатувингиздаги беморлар",
      urgentHint: "Аввал шуларни кўриб чиқинг",
      sumHint: "Барча беморлар бўйича жами",
      noPlan: "Фаол режаси йўқ",
      noPlanHint: "Тайинланган беморларингиздан",
      priorityAll: "Барча устуворликлар",
    },
  },
};
