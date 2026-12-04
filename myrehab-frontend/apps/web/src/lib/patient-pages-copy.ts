import type { LanguageCode } from "@/lib/i18n";

/**
 * The patient workspace pages (Today, Plan, Progress, My disease, Messages,
 * Teleconsult, Documents, Family, Notifications, Settings → Profile): the
 * words their layouts add. Everything a page already said keeps its corpus
 * key (pt*, convo*, …).
 */
export type PatientPagesCopy = {
  careTeamDescription: string;
  /** Filters and list words shared by the patient lists. */
  showLabel: string;
  all: string;
  upcoming: string;
  past: string;
  nextBadge: string;
  askCareTeam: string;
  /** Documents */
  searchDocuments: string;
  documentColumn: string;
  typeColumn: string;
  dateColumn: string;
  statusColumn: string;
  allTypes: string;
  /** Notifications */
  allRead: string;
};

export const patientPagesCopy: Record<LanguageCode, PatientPagesCopy> = {
  en: {
    careTeamDescription: "The doctors assigned to your care.",
    showLabel: "Show",
    all: "All",
    upcoming: "Upcoming",
    past: "Past",
    nextBadge: "Next",
    askCareTeam: "Message your care team",
    searchDocuments: "Search documents",
    documentColumn: "Document",
    typeColumn: "Type",
    dateColumn: "Date",
    statusColumn: "Status",
    allTypes: "All types",
    allRead: "Every notification has been read.",
  },
  uz: {
    careTeamDescription: "Sizga biriktirilgan shifokorlar.",
    showLabel: "Koʻrsatish",
    all: "Barchasi",
    upcoming: "Kelgusi",
    past: "Oʻtgan",
    nextBadge: "Keyingi",
    askCareTeam: "Parvarish jamoangizga yozing",
    searchDocuments: "Hujjatlarni qidirish",
    documentColumn: "Hujjat",
    typeColumn: "Turi",
    dateColumn: "Sana",
    statusColumn: "Holati",
    allTypes: "Barcha turlar",
    allRead: "Barcha bildirishnomalar oʻqilgan.",
  },
  ru: {
    careTeamDescription: "Врачи, назначенные для вашего лечения.",
    showLabel: "Показать",
    all: "Все",
    upcoming: "Предстоящие",
    past: "Прошедшие",
    nextBadge: "Следующая",
    askCareTeam: "Написать лечащей команде",
    searchDocuments: "Поиск документов",
    documentColumn: "Документ",
    typeColumn: "Тип",
    dateColumn: "Дата",
    statusColumn: "Статус",
    allTypes: "Все типы",
    allRead: "Все уведомления прочитаны.",
  },
  "uz-Cyrl": {
    careTeamDescription: "Сизга бириктирилган шифокорлар.",
    showLabel: "Кўрсатиш",
    all: "Барчаси",
    upcoming: "Келгуси",
    past: "Ўтган",
    nextBadge: "Кейинги",
    askCareTeam: "Парвариш жамоангизга ёзинг",
    searchDocuments: "Ҳужжатларни қидириш",
    documentColumn: "Ҳужжат",
    typeColumn: "Тури",
    dateColumn: "Сана",
    statusColumn: "Ҳолати",
    allTypes: "Барча турлар",
    allRead: "Барча билдиришномалар ўқилган.",
  },
};
