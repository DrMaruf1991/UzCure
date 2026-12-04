import type { LanguageCode } from "@/lib/i18n";

/**
 * Words the doctor's Today dashboard adds on top of doctorTodayCopy
 * (workspace-copy.ts): the greeting, the stat cards' footnotes, and the
 * roster, adherence and diagnosis widgets. Keyed by LanguageCode, so a missing
 * translation is a type error.
 */
type DoctorDashboardCopy = {
  greeting: { morning: string; afternoon: string; evening: string };
  missed: string;
  hints: { assigned: string; triage: string; alerts: string; missed: string };
  view: string;
  reviewNow: string;
  next: string;
  scheduleEmptyHint: string;
  patientsSearch: string;
  patientsAll: string;
  assignedAt: string;
  showing: string;
  patientsNoMatch: string;
  adherenceTitle: string;
  adherenceDescription: string;
  adherenceEmpty: string;
  adherenceNotReported: string;
  adherence: string;
  diagnosesTitle: string;
  diagnosesDescription: string;
  diagnosesOther: string;
  queueEmptyHint: string;
  refreshAll: string;
};

export const doctorDashboardCopy: Record<LanguageCode, DoctorDashboardCopy> = {
  en: {
    greeting: { morning: "Good morning", afternoon: "Good afternoon", evening: "Good evening" },
    missed: "Missed doses · 14 days",
    hints: { assigned: "Active assignments", triage: "From today's triage", alerts: "Unresolved clinical work", missed: "Skipped or not taken" },
    view: "View",
    reviewNow: "Review now",
    next: "Next",
    scheduleEmptyHint: "Consultations and case conferences booked for today appear here.",
    patientsSearch: "Search by name, ID or diagnosis",
    patientsAll: "All",
    assignedAt: "Assigned",
    showing: "{shown} of {total} shown",
    patientsNoMatch: "No assigned patient matches this search.",
    adherenceTitle: "Adherence concerns",
    adherenceDescription: "Patients flagged by today's triage.",
    adherenceEmpty: "Today's triage flagged no adherence concerns.",
    adherenceNotReported: "Today's triage did not report adherence concerns.",
    adherence: "Adherence",
    diagnosesTitle: "Patients by diagnosis",
    diagnosesDescription: "Counted from your assigned patient list.",
    diagnosesOther: "Other diagnoses",
    queueEmptyHint: "New items appear here as soon as the service records them.",
    refreshAll: "Refresh all",
  },
  uz: {
    greeting: { morning: "Xayrli tong", afternoon: "Xayrli kun", evening: "Xayrli kech" },
    missed: "Oʻtkazilgan dozalar · 14 kun",
    hints: { assigned: "Faol tayinlovlar", triage: "Bugungi triaj boʻyicha", alerts: "Hal qilinmagan klinik ishlar", missed: "Oʻtkazib yuborilgan yoki qabul qilinmagan" },
    view: "Koʻrish",
    reviewNow: "Hozir koʻrib chiqish",
    next: "Keyingi",
    scheduleEmptyHint: "Bugunga belgilangan maslahatlashuvlar va holat muhokamalari shu yerda chiqadi.",
    patientsSearch: "Ism, ID yoki tashxis boʻyicha qidirish",
    patientsAll: "Barchasi",
    assignedAt: "Tayinlangan",
    showing: "{total} tadan {shown} tasi koʻrsatilmoqda",
    patientsNoMatch: "Qidiruvga mos tayinlangan bemor topilmadi.",
    adherenceTitle: "Rioya muammolari",
    adherenceDescription: "Bugungi triaj belgilagan bemorlar.",
    adherenceEmpty: "Bugungi triaj rioya muammosini qayd etmadi.",
    adherenceNotReported: "Bugungi triaj rioya muammolari haqida maʼlumot bermadi.",
    adherence: "Rioya",
    diagnosesTitle: "Tashxislar kesimida",
    diagnosesDescription: "Tayinlangan bemorlar roʻyxati boʻyicha sanaldi.",
    diagnosesOther: "Boshqa tashxislar",
    queueEmptyHint: "Xizmat yangi ishni qayd etishi bilan u shu yerda paydo boʻladi.",
    refreshAll: "Hammasini yangilash",
  },
  ru: {
    greeting: { morning: "Доброе утро", afternoon: "Добрый день", evening: "Добрый вечер" },
    missed: "Пропущенные дозы · 14 дней",
    hints: { assigned: "Активные назначения", triage: "По сегодняшнему триажу", alerts: "Нерешённая клиническая работа", missed: "Пропущено или не принято" },
    view: "Открыть",
    reviewNow: "Рассмотреть сейчас",
    next: "Далее",
    scheduleEmptyHint: "Здесь появятся консультации и консилиумы, назначенные на сегодня.",
    patientsSearch: "Поиск по имени, ID или диагнозу",
    patientsAll: "Все",
    assignedAt: "Назначен",
    showing: "Показано {shown} из {total}",
    patientsNoMatch: "Нет назначенных пациентов, подходящих под запрос.",
    adherenceTitle: "Проблемы соблюдения",
    adherenceDescription: "Пациенты, отмеченные сегодняшним триажем.",
    adherenceEmpty: "Сегодняшний триаж не выявил проблем соблюдения.",
    adherenceNotReported: "Сегодняшний триаж не сообщил о проблемах соблюдения.",
    adherence: "Соблюдение",
    diagnosesTitle: "Пациенты по диагнозам",
    diagnosesDescription: "Подсчитано по списку назначенных вам пациентов.",
    diagnosesOther: "Другие диагнозы",
    queueEmptyHint: "Новые задачи появятся здесь, как только сервис их зарегистрирует.",
    refreshAll: "Обновить всё",
  },
  "uz-Cyrl": {
    greeting: { morning: "Хайрли тонг", afternoon: "Хайрли кун", evening: "Хайрли кеч" },
    missed: "Ўтказилган дозалар · 14 кун",
    hints: { assigned: "Фаол тайинловлар", triage: "Бугунги триаж бўйича", alerts: "Ҳал қилинмаган клиник ишлар", missed: "Ўтказиб юборилган ёки қабул қилинмаган" },
    view: "Кўриш",
    reviewNow: "Ҳозир кўриб чиқиш",
    next: "Кейинги",
    scheduleEmptyHint: "Бугунга белгиланган маслаҳатлашувлар ва ҳолат муҳокамалари шу ерда чиқади.",
    patientsSearch: "Исм, ID ёки ташхис бўйича қидириш",
    patientsAll: "Барчаси",
    assignedAt: "Тайинланган",
    showing: "{total} тадан {shown} таси кўрсатилмоқда",
    patientsNoMatch: "Қидирувга мос тайинланган бемор топилмади.",
    adherenceTitle: "Риоя муаммолари",
    adherenceDescription: "Бугунги триаж белгилаган беморлар.",
    adherenceEmpty: "Бугунги триаж риоя муаммосини қайд этмади.",
    adherenceNotReported: "Бугунги триаж риоя муаммолари ҳақида маълумот бермади.",
    adherence: "Риоя",
    diagnosesTitle: "Ташхислар кесимида",
    diagnosesDescription: "Тайинланган беморлар рўйхати бўйича саналди.",
    diagnosesOther: "Бошқа ташхислар",
    queueEmptyHint: "Хизмат янги ишни қайд этиши билан у шу ерда пайдо бўлади.",
    refreshAll: "Ҳаммасини янгилаш",
  },
};
