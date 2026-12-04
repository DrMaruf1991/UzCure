import type { LanguageCode } from "@/lib/i18n";

/**
 * The family-doctor (components/uz/gp-panel.tsx, gp-handover-inbox.tsx) and
 * clinic-administrator (clinic-*-gate.tsx) screens: the words of the
 * dashboard figures, list toolbars, filters and row actions that are new with
 * the Align UI layout. Everything these screens already said keeps its corpus
 * key; only new words live here.
 */
export type GpCopy = {
  todayWork: string;
  todayWorkHint: string;
  caseload: string;
  serviceTotalHint: string;
  onThisList: string;
  inQueue: string;
  notAcknowledged: string;
  notAcknowledgedHint: string;
  noFirstContact: string;
  noFirstContactHint: string;
  byTerritory: string;
  byTerritoryHint: string;
  territoryNotRecorded: string;
  queuesHint: string;
  openQueue: string;
  all: string;
  search: string;
  queue: string;
  allQueues: string;
  territory: string;
  allTerritories: string;
  state: string;
  allStates: string;
  patient: string;
  practiceContact: string;
  acknowledgedShort: string;
  notAcknowledgedShort: string;
  contactedShort: string;
  notContactedShort: string;
  actions: string;
  alertsOpen: string;
  alertsUrgent: string;
  alertsUrgentHint: string;
  alertsAwaiting: string;
  alertsAwaitingHint: string;
  severity: string;
  allSeverities: string;
  urgentOnly: string;
  review: string;
  anyReview: string;
  searchAlerts: string;
  alertType: Record<string, string>;
  searchPlans: string;
  plansTotal: string;
  status: string;
  currentPhase: string;
  sentBy: string;
  approved: string;
  phaseOf: string;
  packetsAwaiting: string;
};

export type ClinicCopy = {
  attentionTitle: string;
  attentionDescription: string;
  attentionUnassigned: string;
  attentionSpecialty: string;
  allClear: string;
  viewAll: string;
  searchDoctors: string;
  status: string;
  allDoctors: string;
  specialty: string;
  allSpecialties: string;
  moreActions: string;
  searchPatients: string;
  assignment: string;
  allPatients: string;
  withDoctor: string;
  plan: string;
  anyPlan: string;
  doctor: string;
  assignTitle: string;
  reassignTitle: string;
  responsibleDoctor: string;
  currentDoctor: string;
  searchRequests: string;
  decidedEmpty: string;
  awaitingEmpty: string;
};

export const gpCopy: Record<LanguageCode, GpCopy> = {
  en: {
    todayWork: "Today's work",
    todayWorkHint: "Assignments on today's list",
    caseload: "Caseload",
    serviceTotalHint: "Total stated by the service",
    onThisList: "On this list",
    inQueue: "In this queue",
    notAcknowledged: "Not yet acknowledged",
    notAcknowledgedHint: "By this practice",
    noFirstContact: "No first contact yet",
    noFirstContactHint: "Not recorded by the practice",
    byTerritory: "By territory",
    byTerritoryHint: "Patients on this list, counted by catchment",
    territoryNotRecorded: "Territory not recorded",
    queuesHint: "Each queue lists the patients waiting on that step.",
    openQueue: "Open queue",
    all: "All",
    search: "Search by name, ID or territory",
    queue: "Queue",
    allQueues: "All queues",
    territory: "Territory",
    allTerritories: "All territories",
    state: "Handover state",
    allStates: "All states",
    patient: "Patient",
    practiceContact: "Practice contact",
    acknowledgedShort: "Acknowledged",
    notAcknowledgedShort: "Not acknowledged",
    contactedShort: "First contact made",
    notContactedShort: "No first contact",
    actions: "Actions",
    alertsOpen: "Open alerts",
    alertsUrgent: "Critical or high",
    alertsUrgentHint: "Severity set by the service",
    alertsAwaiting: "Awaiting review",
    alertsAwaitingHint: "Not yet acknowledged by the clinical team",
    severity: "Severity",
    allSeverities: "All severities",
    urgentOnly: "Critical and high",
    review: "Review",
    anyReview: "Any review status",
    searchAlerts: "Search by patient or message",
    alertType: {
      red_flag: "Red flag",
      vitals: "Vital signs",
      lab_result: "Lab result",
      wound: "Wound",
      fall: "Fall",
      adherence: "Adherence",
      symptom: "Symptom",
      deterioration: "Deterioration",
      medication: "Medication",
    },
    searchPlans: "Search by patient",
    plansTotal: "Approved plans",
    status: "Status",
    currentPhase: "Current phase",
    sentBy: "Sent by",
    approved: "Approved",
    phaseOf: "{current} of {total}",
    packetsAwaiting: "{count} awaiting acknowledgement",
  },
  uz: {
    todayWork: "Bugungi ishlar",
    todayWorkHint: "Bugungi roʻyxatdagi biriktiruvlar",
    caseload: "Biriktirilgan bemorlar",
    serviceTotalHint: "Xizmat koʻrsatgan jami",
    onThisList: "Ushbu roʻyxatda",
    inQueue: "Ushbu navbatda",
    notAcknowledged: "Hali tasdiqlanmagan",
    notAcknowledgedHint: "Ushbu amaliyot tomonidan",
    noFirstContact: "Birinchi aloqa hali yoʻq",
    noFirstContactHint: "Amaliyot qayd etmagan",
    byTerritory: "Uchastkalar boʻyicha",
    byTerritoryHint: "Ushbu roʻyxatdagi bemorlar, uchastka boʻyicha",
    territoryNotRecorded: "Uchastka qayd etilmagan",
    queuesHint: "Har bir navbatda shu bosqichni kutayotgan bemorlar bor.",
    openQueue: "Navbatni ochish",
    all: "Barchasi",
    search: "Ism, ID yoki uchastka boʻyicha qidirish",
    queue: "Navbat",
    allQueues: "Barcha navbatlar",
    territory: "Uchastka",
    allTerritories: "Barcha uchastkalar",
    state: "Topshirish holati",
    allStates: "Barcha holatlar",
    patient: "Bemor",
    practiceContact: "Amaliyot aloqasi",
    acknowledgedShort: "Tasdiqlangan",
    notAcknowledgedShort: "Tasdiqlanmagan",
    contactedShort: "Birinchi aloqa qilingan",
    notContactedShort: "Birinchi aloqa yoʻq",
    actions: "Amallar",
    alertsOpen: "Ochiq ogohlantirishlar",
    alertsUrgent: "Kritik yoki yuqori",
    alertsUrgentHint: "Darajani xizmat belgilagan",
    alertsAwaiting: "Koʻrib chiqilishi kutilmoqda",
    alertsAwaitingHint: "Klinik jamoa hali tasdiqlamagan",
    severity: "Darajasi",
    allSeverities: "Barcha darajalar",
    urgentOnly: "Kritik va yuqori",
    review: "Koʻrib chiqish",
    anyReview: "Har qanday holat",
    searchAlerts: "Bemor yoki xabar boʻyicha qidirish",
    alertType: {
      red_flag: "Xavfli belgi",
      vitals: "Hayotiy koʻrsatkichlar",
      lab_result: "Tahlil natijasi",
      wound: "Jarohat",
      fall: "Yiqilish",
      adherence: "Rejaga rioya",
      symptom: "Simptom",
      deterioration: "Ahvol yomonlashuvi",
      medication: "Dori-darmon",
    },
    searchPlans: "Bemor boʻyicha qidirish",
    plansTotal: "Tasdiqlangan rejalar",
    status: "Holat",
    currentPhase: "Joriy bosqich",
    sentBy: "Yuborgan",
    approved: "Tasdiqlangan",
    phaseOf: "{current} / {total}",
    packetsAwaiting: "{count} ta tasdiqlash kutilmoqda",
  },
  ru: {
    todayWork: "Работа на сегодня",
    todayWorkHint: "Прикрепления в списке на сегодня",
    caseload: "Прикреплённые пациенты",
    serviceTotalHint: "Итог, указанный сервисом",
    onThisList: "В этом списке",
    inQueue: "В этой очереди",
    notAcknowledged: "Ещё не подтверждены",
    notAcknowledgedHint: "Этой практикой",
    noFirstContact: "Первого контакта ещё нет",
    noFirstContactHint: "Практика не зафиксировала",
    byTerritory: "По участкам",
    byTerritoryHint: "Пациенты этого списка по участкам",
    territoryNotRecorded: "Участок не указан",
    queuesHint: "В каждой очереди — пациенты, ожидающие этого шага.",
    openQueue: "Открыть очередь",
    all: "Все",
    search: "Поиск по имени, ID или участку",
    queue: "Очередь",
    allQueues: "Все очереди",
    territory: "Участок",
    allTerritories: "Все участки",
    state: "Статус передачи",
    allStates: "Все статусы",
    patient: "Пациент",
    practiceContact: "Контакт практики",
    acknowledgedShort: "Подтверждено",
    notAcknowledgedShort: "Не подтверждено",
    contactedShort: "Первый контакт был",
    notContactedShort: "Первого контакта нет",
    actions: "Действия",
    alertsOpen: "Открытые оповещения",
    alertsUrgent: "Критические или высокие",
    alertsUrgentHint: "Серьёзность указана сервисом",
    alertsAwaiting: "Ожидают рассмотрения",
    alertsAwaitingHint: "Клиническая команда ещё не подтвердила",
    severity: "Серьёзность",
    allSeverities: "Любая серьёзность",
    urgentOnly: "Критические и высокие",
    review: "Рассмотрение",
    anyReview: "Любой статус",
    searchAlerts: "Поиск по пациенту или сообщению",
    alertType: {
      red_flag: "Тревожный признак",
      vitals: "Жизненные показатели",
      lab_result: "Результат анализа",
      wound: "Рана",
      fall: "Падение",
      adherence: "Приверженность",
      symptom: "Симптом",
      deterioration: "Ухудшение",
      medication: "Лекарства",
    },
    searchPlans: "Поиск по пациенту",
    plansTotal: "Утверждённые планы",
    status: "Статус",
    currentPhase: "Текущий этап",
    sentBy: "Отправитель",
    approved: "Утверждён",
    phaseOf: "{current} из {total}",
    packetsAwaiting: "Ожидают подтверждения: {count}",
  },
  "uz-Cyrl": {
    todayWork: "Бугунги ишлар",
    todayWorkHint: "Бугунги рўйхатдаги бириктирувлар",
    caseload: "Бириктирилган беморлар",
    serviceTotalHint: "Хизмат кўрсатган жами",
    onThisList: "Ушбу рўйхатда",
    inQueue: "Ушбу навбатда",
    notAcknowledged: "Ҳали тасдиқланмаган",
    notAcknowledgedHint: "Ушбу амалиёт томонидан",
    noFirstContact: "Биринчи алоқа ҳали йўқ",
    noFirstContactHint: "Амалиёт қайд этмаган",
    byTerritory: "Участкалар бўйича",
    byTerritoryHint: "Ушбу рўйхатдаги беморлар, участка бўйича",
    territoryNotRecorded: "Участка қайд этилмаган",
    queuesHint: "Ҳар бир навбатда шу босқични кутаётган беморлар бор.",
    openQueue: "Навбатни очиш",
    all: "Барчаси",
    search: "Исм, ID ёки участка бўйича қидириш",
    queue: "Навбат",
    allQueues: "Барча навбатлар",
    territory: "Участка",
    allTerritories: "Барча участкалар",
    state: "Топшириш ҳолати",
    allStates: "Барча ҳолатлар",
    patient: "Бемор",
    practiceContact: "Амалиёт алоқаси",
    acknowledgedShort: "Тасдиқланган",
    notAcknowledgedShort: "Тасдиқланмаган",
    contactedShort: "Биринчи алоқа қилинган",
    notContactedShort: "Биринчи алоқа йўқ",
    actions: "Амаллар",
    alertsOpen: "Очиқ огоҳлантиришлар",
    alertsUrgent: "Критик ёки юқори",
    alertsUrgentHint: "Даражани хизмат белгилаган",
    alertsAwaiting: "Кўриб чиқилиши кутилмоқда",
    alertsAwaitingHint: "Клиник жамоа ҳали тасдиқламаган",
    severity: "Даражаси",
    allSeverities: "Барча даражалар",
    urgentOnly: "Критик ва юқори",
    review: "Кўриб чиқиш",
    anyReview: "Ҳар қандай ҳолат",
    searchAlerts: "Бемор ёки хабар бўйича қидириш",
    alertType: {
      red_flag: "Хавфли белги",
      vitals: "Ҳаётий кўрсаткичлар",
      lab_result: "Таҳлил натижаси",
      wound: "Жароҳат",
      fall: "Йиқилиш",
      adherence: "Режага риоя",
      symptom: "Симптом",
      deterioration: "Аҳвол ёмонлашуви",
      medication: "Дори-дармон",
    },
    searchPlans: "Бемор бўйича қидириш",
    plansTotal: "Тасдиқланган режалар",
    status: "Ҳолат",
    currentPhase: "Жорий босқич",
    sentBy: "Юборган",
    approved: "Тасдиқланган",
    phaseOf: "{current} / {total}",
    packetsAwaiting: "{count} та тасдиқлаш кутилмоқда",
  },
};

export const clinicCopy: Record<LanguageCode, ClinicCopy> = {
  en: {
    attentionTitle: "Needs your attention",
    attentionDescription: "Decisions waiting on the clinic",
    attentionUnassigned: "Patients without a doctor",
    attentionSpecialty: "Specialty changes requested",
    allClear: "Nothing is waiting on a decision.",
    viewAll: "View all",
    searchDoctors: "Search by name or phone",
    status: "Status",
    allDoctors: "All doctors",
    specialty: "Specialty",
    allSpecialties: "All specialties",
    moreActions: "More actions: {name}",
    searchPatients: "Search by name or diagnosis",
    assignment: "Assignment",
    allPatients: "All patients",
    withDoctor: "With a doctor",
    plan: "Plan",
    anyPlan: "Any plan status",
    doctor: "Doctor",
    assignTitle: "Assign a doctor",
    reassignTitle: "Change the responsible doctor",
    responsibleDoctor: "Responsible doctor",
    currentDoctor: "Currently: {name}",
    searchRequests: "Search by doctor",
    decidedEmpty: "No decided requests yet.",
    awaitingEmpty: "No doctor is waiting for your decision.",
  },
  uz: {
    attentionTitle: "Eʼtiboringizni kutmoqda",
    attentionDescription: "Klinika qarorini kutayotgan ishlar",
    attentionUnassigned: "Shifokorsiz bemorlar",
    attentionSpecialty: "Mutaxassislikni oʻzgartirish soʻrovlari",
    allClear: "Qaror kutayotgan ish yoʻq.",
    viewAll: "Barchasini koʻrish",
    searchDoctors: "Ism yoki telefon boʻyicha qidirish",
    status: "Holat",
    allDoctors: "Barcha shifokorlar",
    specialty: "Mutaxassislik",
    allSpecialties: "Barcha mutaxassisliklar",
    moreActions: "Boshqa amallar: {name}",
    searchPatients: "Ism yoki tashxis boʻyicha qidirish",
    assignment: "Biriktirish",
    allPatients: "Barcha bemorlar",
    withDoctor: "Shifokori bor",
    plan: "Reja",
    anyPlan: "Har qanday reja holati",
    doctor: "Shifokor",
    assignTitle: "Shifokor biriktirish",
    reassignTitle: "Masʼul shifokorni almashtirish",
    responsibleDoctor: "Masʼul shifokor",
    currentDoctor: "Hozir: {name}",
    searchRequests: "Shifokor boʻyicha qidirish",
    decidedEmpty: "Hali hal qilingan soʻrov yoʻq.",
    awaitingEmpty: "Qaroringizni kutayotgan shifokor yoʻq.",
  },
  ru: {
    attentionTitle: "Требует вашего внимания",
    attentionDescription: "Решения, которые ждут клинику",
    attentionUnassigned: "Пациенты без врача",
    attentionSpecialty: "Запросы на смену специальности",
    allClear: "Ничего не ждёт решения.",
    viewAll: "Смотреть все",
    searchDoctors: "Поиск по имени или телефону",
    status: "Статус",
    allDoctors: "Все врачи",
    specialty: "Специальность",
    allSpecialties: "Все специальности",
    moreActions: "Другие действия: {name}",
    searchPatients: "Поиск по имени или диагнозу",
    assignment: "Назначение",
    allPatients: "Все пациенты",
    withDoctor: "С врачом",
    plan: "План",
    anyPlan: "Любой статус плана",
    doctor: "Врач",
    assignTitle: "Назначить врача",
    reassignTitle: "Сменить ответственного врача",
    responsibleDoctor: "Ответственный врач",
    currentDoctor: "Сейчас: {name}",
    searchRequests: "Поиск по врачу",
    decidedEmpty: "Решённых заявок пока нет.",
    awaitingEmpty: "Никто из врачей не ждёт вашего решения.",
  },
  "uz-Cyrl": {
    attentionTitle: "Эътиборингизни кутмоқда",
    attentionDescription: "Клиника қарорини кутаётган ишлар",
    attentionUnassigned: "Шифокорсиз беморлар",
    attentionSpecialty: "Мутахассисликни ўзгартириш сўровлари",
    allClear: "Қарор кутаётган иш йўқ.",
    viewAll: "Барчасини кўриш",
    searchDoctors: "Исм ёки телефон бўйича қидириш",
    status: "Ҳолат",
    allDoctors: "Барча шифокорлар",
    specialty: "Мутахассислик",
    allSpecialties: "Барча мутахассисликлар",
    moreActions: "Бошқа амаллар: {name}",
    searchPatients: "Исм ёки ташхис бўйича қидириш",
    assignment: "Бириктириш",
    allPatients: "Барча беморлар",
    withDoctor: "Шифокори бор",
    plan: "Режа",
    anyPlan: "Ҳар қандай режа ҳолати",
    doctor: "Шифокор",
    assignTitle: "Шифокор бириктириш",
    reassignTitle: "Масъул шифокорни алмаштириш",
    responsibleDoctor: "Масъул шифокор",
    currentDoctor: "Ҳозир: {name}",
    searchRequests: "Шифокор бўйича қидириш",
    decidedEmpty: "Ҳали ҳал қилинган сўров йўқ.",
    awaitingEmpty: "Қарорингизни кутаётган шифокор йўқ.",
  },
};
