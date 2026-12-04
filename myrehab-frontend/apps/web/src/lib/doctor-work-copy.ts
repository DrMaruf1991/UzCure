import type { LanguageCode } from "@/lib/i18n";
import { counter, type CountFn } from "@/lib/i18n/counted";

/**
 * The doctor's clinical work pages rebuilt on the Align UI kit — MDT, MyHub,
 * Audit (with earnings), the Inbox alert feed and the Settings clinic card.
 * Only the words those layouts added (table columns, filter controls, form
 * labels that used to be placeholders); everything the pages already said
 * keeps its corpus key.
 */
export type DoctorWorkCopy = {
  mdt: {
    sessionsActive: string;
    sessionsRecent: string;
    colScheduled: string;
    colInvited: string;
    colActions: string;
    recentEmpty: string;
    todayEmptyHint: string;
    invitesSelected: string;
    invitesRequired: string;
    doctorsEmpty: string;
    doctorsEmptyHint: string;
    verified: string;
    formCase: string;
    assessment: string;
    recommendation: string;
    rationale: string;
    confidence: string;
    planChange: string;
    stance: string;
    actionItem: string;
    proposalReason: string;
    impact: string;
  };
  inbox: {
    figures: string;
  };
  audit: {
    search: string;
    statusAll: string;
    reviewAll: string;
    colTime: string;
    colAction: string;
    colSystem: string;
    colReview: string;
    colDuration: string;
    reviewNotRequired: string;
    recentNote: CountFn;
    filters: string;
    seconds: string;
  };
  hub: {
    kindJournal: string;
    kindQuestion: string;
    kindCase: string;
    kindEvent: string;
    figures: string;
  };
  clinics: {
    activeGroup: string;
  };
};

export const doctorWorkCopy: Record<LanguageCode, DoctorWorkCopy> = {
  en: {
    mdt: {
      sessionsActive: "Today and live",
      sessionsRecent: "Recently completed",
      colScheduled: "Scheduled",
      colInvited: "Invited",
      colActions: "Actions",
      recentEmpty: "No case conference was completed recently.",
      todayEmptyHint: "Create a case conference to bring colleagues in on a patient.",
      invitesSelected: "{count} selected",
      invitesRequired: "Choose at least one clinician to invite.",
      doctorsEmpty: "No eligible clinician was found.",
      doctorsEmptyHint: "Search by name or specialty to find a colleague.",
      verified: "Verified",
      formCase: "Case and schedule",
      assessment: "Assessment",
      recommendation: "Recommendation",
      rationale: "Rationale",
      confidence: "Confidence",
      planChange: "Plan change",
      stance: "Stance",
      actionItem: "Action item",
      proposalReason: "Clinical reason",
      impact: "Expected impact (JSON)",
    },
    inbox: {
      figures: "Inbox summary",
    },
    audit: {
      search: "Search by action, patient or system",
      statusAll: "All statuses",
      reviewAll: "All records",
      colTime: "Time",
      colAction: "Action",
      colSystem: "System",
      colReview: "Review",
      colDuration: "Duration",
      reviewNotRequired: "Not required",
      recentNote: counter("en", { one: "The most recent {shown} of {n} record is listed.", other: "The {shown} most recent of {n} records are listed." }),
      filters: "Filter records",
      seconds: "{seconds} s",
    },
    hub: {
      kindJournal: "News",
      kindQuestion: "Board question",
      kindCase: "Clinical case",
      kindEvent: "Event",
      figures: "Learning summary",
    },
    clinics: {
      activeGroup: "Clinics you belong to",
    },
  },
  uz: {
    mdt: {
      sessionsActive: "Bugun va jonli",
      sessionsRecent: "Yaqinda yakunlangan",
      colScheduled: "Rejalashtirilgan vaqt",
      colInvited: "Taklif qilingan",
      colActions: "Amallar",
      recentEmpty: "Yaqinda yakunlangan klinik konsilium yoʻq.",
      todayEmptyHint: "Hamkasblarni bemor muhokamasiga jalb qilish uchun klinik konsilium yarating.",
      invitesSelected: "{count} ta tanlandi",
      invitesRequired: "Kamida bitta shifokorni taklif qiling.",
      doctorsEmpty: "Mos shifokor topilmadi.",
      doctorsEmptyHint: "Hamkasbni ism yoki mutaxassislik boʻyicha qidiring.",
      verified: "Tasdiqlangan",
      formCase: "Holat va jadval",
      assessment: "Baholash",
      recommendation: "Tavsiya",
      rationale: "Asoslash",
      confidence: "Ishonch darajasi",
      planChange: "Rejani oʻzgartirish",
      stance: "Pozitsiya",
      actionItem: "Vazifa",
      proposalReason: "Klinik sabab",
      impact: "Kutilayotgan taʼsir (JSON)",
    },
    inbox: {
      figures: "Xabarlar xulosasi",
    },
    audit: {
      search: "Amal, bemor yoki tizim boʻyicha qidirish",
      statusAll: "Barcha holatlar",
      reviewAll: "Barcha yozuvlar",
      colTime: "Vaqt",
      colAction: "Amal",
      colSystem: "Tizim",
      colReview: "Koʻrik",
      colDuration: "Davomiylik",
      reviewNotRequired: "Talab qilinmaydi",
      recentNote: counter("uz", { one: "{n} ta yozuvdan eng soʻnggi {shown} tasi koʻrsatilmoqda.", other: "{n} ta yozuvdan eng soʻnggi {shown} tasi koʻrsatilmoqda." }),
      filters: "Yozuvlarni saralash",
      seconds: "{seconds} s",
    },
    hub: {
      kindJournal: "Yangilik",
      kindQuestion: "Malaka savoli",
      kindCase: "Klinik holat",
      kindEvent: "Tadbir",
      figures: "Taʼlim xulosasi",
    },
    clinics: {
      activeGroup: "Siz aʼzo boʻlgan klinikalar",
    },
  },
  ru: {
    mdt: {
      sessionsActive: "Сегодня и в эфире",
      sessionsRecent: "Недавно завершённые",
      colScheduled: "Время",
      colInvited: "Приглашено",
      colActions: "Действия",
      recentEmpty: "Недавно завершённых консилиумов нет.",
      todayEmptyHint: "Создайте консилиум, чтобы привлечь коллег к обсуждению пациента.",
      invitesSelected: "Выбрано: {count}",
      invitesRequired: "Выберите хотя бы одного врача для приглашения.",
      doctorsEmpty: "Подходящие врачи не найдены.",
      doctorsEmptyHint: "Найдите коллегу по имени или специальности.",
      verified: "Подтверждён",
      formCase: "Случай и время",
      assessment: "Оценка",
      recommendation: "Рекомендация",
      rationale: "Обоснование",
      confidence: "Уверенность",
      planChange: "Изменение плана",
      stance: "Позиция",
      actionItem: "Задача",
      proposalReason: "Клиническое обоснование",
      impact: "Ожидаемое влияние (JSON)",
    },
    inbox: {
      figures: "Сводка входящих",
    },
    audit: {
      search: "Поиск по действию, пациенту или системе",
      statusAll: "Все статусы",
      reviewAll: "Все записи",
      colTime: "Время",
      colAction: "Действие",
      colSystem: "Система",
      colReview: "Проверка",
      colDuration: "Длительность",
      reviewNotRequired: "Не требуется",
      recentNote: counter("ru", { one: "Показаны последние {shown} из {n} записи.", few: "Показаны последние {shown} из {n} записей.", many: "Показаны последние {shown} из {n} записей.", other: "Показаны последние {shown} из {n} записи." }),
      filters: "Фильтр записей",
      seconds: "{seconds} с",
    },
    hub: {
      kindJournal: "Новость",
      kindQuestion: "Экзаменационный вопрос",
      kindCase: "Клинический случай",
      kindEvent: "Мероприятие",
      figures: "Сводка обучения",
    },
    clinics: {
      activeGroup: "Ваши клиники",
    },
  },
  "uz-Cyrl": {
    mdt: {
      sessionsActive: "Бугун ва жонли",
      sessionsRecent: "Яқинда якунланган",
      colScheduled: "Режалаштирилган вақт",
      colInvited: "Таклиф қилинган",
      colActions: "Амаллар",
      recentEmpty: "Яқинда якунланган клиник консилиум йўқ.",
      todayEmptyHint: "Ҳамкасбларни бемор муҳокамасига жалб қилиш учун клиник консилиум яратинг.",
      invitesSelected: "{count} та танланди",
      invitesRequired: "Камида битта шифокорни таклиф қилинг.",
      doctorsEmpty: "Мос шифокор топилмади.",
      doctorsEmptyHint: "Ҳамкасбни исм ёки мутахассислик бўйича қидиринг.",
      verified: "Тасдиқланган",
      formCase: "Ҳолат ва жадвал",
      assessment: "Баҳолаш",
      recommendation: "Тавсия",
      rationale: "Асослаш",
      confidence: "Ишонч даражаси",
      planChange: "Режани ўзгартириш",
      stance: "Позиция",
      actionItem: "Вазифа",
      proposalReason: "Клиник сабаб",
      impact: "Кутилаётган таъсир (JSON)",
    },
    inbox: {
      figures: "Хабарлар хулосаси",
    },
    audit: {
      search: "Амал, бемор ёки тизим бўйича қидириш",
      statusAll: "Барча ҳолатлар",
      reviewAll: "Барча ёзувлар",
      colTime: "Вақт",
      colAction: "Амал",
      colSystem: "Тизим",
      colReview: "Кўрик",
      colDuration: "Давомийлик",
      reviewNotRequired: "Талаб қилинмайди",
      recentNote: counter("uz-Cyrl", { one: "{n} та ёзувдан энг сўнгги {shown} таси кўрсатилмоқда.", other: "{n} та ёзувдан энг сўнгги {shown} таси кўрсатилмоқда." }),
      filters: "Ёзувларни саралаш",
      seconds: "{seconds} с",
    },
    hub: {
      kindJournal: "Янгилик",
      kindQuestion: "Малака саволи",
      kindCase: "Клиник ҳолат",
      kindEvent: "Тадбир",
      figures: "Таълим хулосаси",
    },
    clinics: {
      activeGroup: "Сиз аъзо бўлган клиникалар",
    },
  },
};
