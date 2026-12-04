import type { LanguageCode } from "@/lib/i18n";

/**
 * Words the rebuilt clinic-administrator pages say (components/clinic-*-gate.tsx,
 * components/clinic-admin-parts.tsx) that the corpus does not already hold.
 * Everything those pages said before keeps its corpus key.
 */
export type ClinicUiCopy = {
  /** Footer range of a paginated list: "11–20 of 23". */
  range: string;
  /** Footer of an overview list that shows the first rows of a longer one: "8 of 32". */
  shownOf: string;
  /** Accessible name of a list filter. */
  filterLabel: string;
  /** The filter option that shows every row. */
  filterAll: string;
  /** Accessible name of a row's "more actions" menu button. */
  rowActions: string;
  /** Overview footer link to the full patient list. */
  allPatients: string;
  /** Overview footer link to the full doctor list. */
  allDoctors: string;
  /** Hint under the unassigned-patients figure. */
  unassignedHint: string;
  /** Doctors page search placeholder. */
  doctorSearch: string;
  /** Doctors page filter: doctors not verified yet. */
  filterUnverified: string;
  /** Accessible name of the doctor list's pager. */
  doctorPages: string;
  /** Patients page search placeholder. */
  patientSearch: string;
  /** Patients page filter: patients with a responsible doctor. */
  filterAssigned: string;
  /** Column of the plan state. */
  colPlan: string;
  /** Column of the assign control. */
  colAssignment: string;
  /** Hint under the verified-doctors figure on the patients page. */
  verifiedDoctorsHint: string;
  /** Accessible name of the patient list's pager. */
  patientPages: string;
  /** Accessible name of the decided-requests pager. */
  decidedPages: string;
};

export const clinicUiCopy: Record<LanguageCode, ClinicUiCopy> = {
  en: {
    range: "{from}–{to} of {total}",
    shownOf: "{shown} of {total}",
    filterLabel: "Filter",
    filterAll: "All",
    rowActions: "More actions: {name}",
    allPatients: "All patients",
    allDoctors: "All doctors",
    unassignedHint: "No doctor assigned yet",
    doctorSearch: "Search by name or phone",
    filterUnverified: "Unverified",
    doctorPages: "Doctor list pages",
    patientSearch: "Search by name or diagnosis",
    filterAssigned: "Assigned",
    colPlan: "Plan",
    colAssignment: "Assignment",
    verifiedDoctorsHint: "Verified, can take patients",
    patientPages: "Patient list pages",
    decidedPages: "Decided request pages",
  },
  uz: {
    range: "{total} tadan {from}–{to}",
    shownOf: "{total} tadan {shown} ta",
    filterLabel: "Saralash",
    filterAll: "Barchasi",
    rowActions: "Boshqa amallar: {name}",
    allPatients: "Barcha bemorlar",
    allDoctors: "Barcha shifokorlar",
    unassignedHint: "Hali shifokor biriktirilmagan",
    doctorSearch: "Ism yoki telefon boʻyicha qidirish",
    filterUnverified: "Tasdiqlanmagan",
    doctorPages: "Shifokorlar roʻyxati sahifalari",
    patientSearch: "Ism yoki tashxis boʻyicha qidirish",
    filterAssigned: "Biriktirilgan",
    colPlan: "Reja",
    colAssignment: "Biriktirish",
    verifiedDoctorsHint: "Tasdiqlangan, bemor qabul qila oladi",
    patientPages: "Bemorlar roʻyxati sahifalari",
    decidedPages: "Hal qilingan soʻrovlar sahifalari",
  },
  ru: {
    range: "{from}–{to} из {total}",
    shownOf: "{shown} из {total}",
    filterLabel: "Фильтр",
    filterAll: "Все",
    rowActions: "Другие действия: {name}",
    allPatients: "Все пациенты",
    allDoctors: "Все врачи",
    unassignedHint: "Врач ещё не назначен",
    doctorSearch: "Поиск по имени или телефону",
    filterUnverified: "Не подтверждены",
    doctorPages: "Страницы списка врачей",
    patientSearch: "Поиск по имени или диагнозу",
    filterAssigned: "Назначен врач",
    colPlan: "План",
    colAssignment: "Назначение",
    verifiedDoctorsHint: "Подтверждены, могут принимать пациентов",
    patientPages: "Страницы списка пациентов",
    decidedPages: "Страницы решённых заявок",
  },
  "uz-Cyrl": {
    range: "{total} тадан {from}–{to}",
    shownOf: "{total} тадан {shown} та",
    filterLabel: "Саралаш",
    filterAll: "Барчаси",
    rowActions: "Бошқа амаллар: {name}",
    allPatients: "Барча беморлар",
    allDoctors: "Барча шифокорлар",
    unassignedHint: "Ҳали шифокор бириктирилмаган",
    doctorSearch: "Исм ёки телефон бўйича қидириш",
    filterUnverified: "Тасдиқланмаган",
    doctorPages: "Шифокорлар рўйхати саҳифалари",
    patientSearch: "Исм ёки ташхис бўйича қидириш",
    filterAssigned: "Бириктирилган",
    colPlan: "Режа",
    colAssignment: "Бириктириш",
    verifiedDoctorsHint: "Тасдиқланган, бемор қабул қила олади",
    patientPages: "Беморлар рўйхати саҳифалари",
    decidedPages: "Ҳал қилинган сўровлар саҳифалари",
  },
};
