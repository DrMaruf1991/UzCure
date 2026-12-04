import type { LanguageCode } from "@/lib/i18n";

/**
 * The doctor Inbox's own words (both views), added with the three-pane
 * messenger and the triage feed. The older sentences stay where they were:
 * the channel names and "not available" notes in doctor-messages-gate.tsx,
 * the feed and queue sentences in doctor-inbox-gate.tsx, the chat's own
 * words in messenger-copy.ts.
 */
export type InboxCopy = {
  /* messenger: the patient pane */
  contextTitle: string;
  showContext: string;
  hideContext: string;
  patientIdShort: string;
  lastSeen: string;
  notSeen: string;
  conversation: string;
  messageCount: string;
  since: string;
  factDiagnosis: string;
  factMedications: string;
  factLastPain: string;
  factAlerts: string;
  factFlags: string;
  factMdt: string;
  noneRecorded: string;
  painValue: string;
  painScoreOnly: string;
  recordLoading: string;
  recordUnavailable: string;
  recordForbidden: string;
  recordRetry: string;
  /* messenger: MDT */
  mdtTeam: string;
  mdtPatient: string;
  mdtReadOnly: string;
  goToMdt: string;
  /* alerts view */
  triageTitle: string;
  bySeverity: string;
  noCensus: string;
  needsAction: string;
  handled: string;
};

export const inboxCopy: Record<LanguageCode, InboxCopy> = {
  en: {
    contextTitle: "Patient details",
    showContext: "Show patient details",
    hideContext: "Hide patient details",
    patientIdShort: "ID {id}",
    lastSeen: "Last seen",
    notSeen: "Not reported",
    conversation: "This conversation",
    messageCount: "Messages",
    since: "First message",
    factDiagnosis: "Diagnosis",
    factMedications: "Active medications",
    factLastPain: "Last pain report",
    factAlerts: "Unresolved clinical alerts",
    factFlags: "Safety flags in sessions",
    factMdt: "MDT lead",
    noneRecorded: "None recorded",
    painValue: "{score}/10 · {site} · {date}",
    painScoreOnly: "{score}/10 · {date}",
    recordLoading: "Reading the patient record…",
    recordUnavailable: "The patient record could not be read. The conversation is unaffected.",
    recordForbidden: "This patient's record is not open to you.",
    recordRetry: "Read the record again",
    mdtTeam: "MDT team",
    mdtPatient: "Patient",
    mdtReadOnly: "MDT discussion is read here; replies are written in the MDT case.",
    goToMdt: "Go to MDT chats",
    triageTitle: "Triage summary",
    bySeverity: "By severity",
    noCensus: "The service did not report a severity breakdown for this feed.",
    needsAction: "Awaiting action",
    handled: "Handled",
  },
  uz: {
    contextTitle: "Bemor maʼlumotlari",
    showContext: "Bemor maʼlumotlarini koʻrsatish",
    hideContext: "Bemor maʼlumotlarini yashirish",
    patientIdShort: "ID {id}",
    lastSeen: "Oxirgi faollik",
    notSeen: "Maʼlum emas",
    conversation: "Ushbu suhbat",
    messageCount: "Xabarlar",
    since: "Birinchi xabar",
    factDiagnosis: "Tashxis",
    factMedications: "Faol dorilar",
    factLastPain: "Oxirgi ogʻriq qaydi",
    factAlerts: "Hal qilinmagan klinik ogohlantirishlar",
    factFlags: "Mashgʻulotlardagi xavf belgilari",
    factMdt: "MDT rahbari",
    noneRecorded: "Qayd etilmagan",
    painValue: "{score}/10 · {site} · {date}",
    painScoreOnly: "{score}/10 · {date}",
    recordLoading: "Bemor yozuvi oʻqilmoqda…",
    recordUnavailable: "Bemor yozuvini oʻqib boʻlmadi. Suhbatga taʼsir qilmaydi.",
    recordForbidden: "Bu bemorning yozuvi siz uchun ochiq emas.",
    recordRetry: "Yozuvni qayta oʻqish",
    mdtTeam: "MDT jamoasi",
    mdtPatient: "Bemor",
    mdtReadOnly: "MDT muhokamasi shu yerda oʻqiladi; javoblar MDT holatida yoziladi.",
    goToMdt: "MDT suhbatlariga oʻtish",
    triageTitle: "Saralash xulosasi",
    bySeverity: "Jiddiylik boʻyicha",
    noCensus: "Xizmat bu roʻyxat uchun jiddiylik taqsimotini bermadi.",
    needsAction: "Amal kutilmoqda",
    handled: "Koʻrib chiqilgan",
  },
  ru: {
    contextTitle: "Сведения о пациенте",
    showContext: "Показать сведения о пациенте",
    hideContext: "Скрыть сведения о пациенте",
    patientIdShort: "ID {id}",
    lastSeen: "Был(а) в сети",
    notSeen: "Не сообщается",
    conversation: "Эта переписка",
    messageCount: "Сообщений",
    since: "Первое сообщение",
    factDiagnosis: "Диагноз",
    factMedications: "Активные препараты",
    factLastPain: "Последняя запись о боли",
    factAlerts: "Нерешённые клинические оповещения",
    factFlags: "Сигналы безопасности на занятиях",
    factMdt: "Руководитель MDT",
    noneRecorded: "Не записано",
    painValue: "{score}/10 · {site} · {date}",
    painScoreOnly: "{score}/10 · {date}",
    recordLoading: "Читаем карту пациента…",
    recordUnavailable: "Не удалось прочитать карту пациента. На переписку это не влияет.",
    recordForbidden: "Карта этого пациента вам недоступна.",
    recordRetry: "Прочитать карту снова",
    mdtTeam: "Команда MDT",
    mdtPatient: "Пациент",
    mdtReadOnly: "Обсуждение MDT читается здесь; ответы пишутся в деле MDT.",
    goToMdt: "Перейти к чатам MDT",
    triageTitle: "Сводка сортировки",
    bySeverity: "По серьёзности",
    noCensus: "Сервис не сообщил распределение по серьёзности для этой ленты.",
    needsAction: "Ожидают действия",
    handled: "Обработаны",
  },
  "uz-Cyrl": {
    contextTitle: "Бемор маълумотлари",
    showContext: "Бемор маълумотларини кўрсатиш",
    hideContext: "Бемор маълумотларини яшириш",
    patientIdShort: "ID {id}",
    lastSeen: "Охирги фаоллик",
    notSeen: "Маълум эмас",
    conversation: "Ушбу суҳбат",
    messageCount: "Хабарлар",
    since: "Биринчи хабар",
    factDiagnosis: "Ташхис",
    factMedications: "Фаол дорилар",
    factLastPain: "Охирги оғриқ қайди",
    factAlerts: "Ҳал қилинмаган клиник огоҳлантиришлар",
    factFlags: "Машғулотлардаги хавф белгилари",
    factMdt: "MDT раҳбари",
    noneRecorded: "Қайд этилмаган",
    painValue: "{score}/10 · {site} · {date}",
    painScoreOnly: "{score}/10 · {date}",
    recordLoading: "Бемор ёзуви ўқилмоқда…",
    recordUnavailable: "Бемор ёзувини ўқиб бўлмади. Суҳбатга таъсир қилмайди.",
    recordForbidden: "Бу беморнинг ёзуви сиз учун очиқ эмас.",
    recordRetry: "Ёзувни қайта ўқиш",
    mdtTeam: "MDT жамоаси",
    mdtPatient: "Бемор",
    mdtReadOnly: "MDT муҳокамаси шу ерда ўқилади; жавоблар MDT ҳолатида ёзилади.",
    goToMdt: "MDT суҳбатларига ўтиш",
    triageTitle: "Саралаш хулосаси",
    bySeverity: "Жиддийлик бўйича",
    noCensus: "Хизмат бу рўйхат учун жиддийлик тақсимотини бермади.",
    needsAction: "Амал кутилмоқда",
    handled: "Кўриб чиқилган",
  },
};
