import type { LanguageCode } from "@/lib/i18n";

/**
 * MyHub (/dashboard/news): the doctor's professional-learning hub. The words
 * the redesigned page owns — hero, figures, the Today digest, the section
 * headers and filters, the card and reader labels. Every sentence a spec
 * asserts (the notices, the empty and saved sentences, the reader's action
 * names) keeps its corpus key and is read through t().
 */
export type MyhubCopy = {
  tabs: readonly [string, string, string, string, string, string];
  sections: string;
  specialty: string;
  status: string;
  none: string;
  verified: string;
  pending: string;
  change: string;
  companion: string;
  description: string;
  progressLabel: string;
  streak: string;
  accuracy: string;
  lastActivity: string;
  learningItems: string;
  learningItemsHint: string;
  unreadJournals: string;
  unreadJournalsHint: string;
  completedCases: string;
  completedCasesHint: string;
  questionsAnswered: string;
  correctHint: string;
  kindJournal: string;
  kindQuestion: string;
  kindCase: string;
  kindEvent: string;
  evidence: string;
  evidenceLevel: string;
  studyDesign: string;
  sampleSize: string;
  level: string;
  week: string;
  difficulty: Record<"basic" | "intermediate" | "advanced", string>;
  caseTypes: Record<string, string>;
  eventTypes: Record<string, string>;
  online: string;
  inPerson: string;
  read: string;
  unread: string;
  retracted: string;
  saved: string;
  answered: string;
  unanswered: string;
  available: string;
  completed: string;
  review: string;
  registrationOpen: string;
  registrationMissing: string;
  filterLabel: string;
  filters: Record<"unread" | "saved" | "unanswered" | "answered" | "available" | "completed", string>;
  all: string;
  searchPlaceholder: string;
  todayReading: string;
  todayReadingHint: string;
  todayQuestion: string;
  todayQuestionHint: string;
  todayCase: string;
  todayCaseHint: string;
  todayEvent: string;
  todayEventHint: string;
  boardsIntro: string;
  savedIntro: string;
  emptyNews: string;
  emptyBoards: string;
  emptyCases: string;
  emptyCme: string;
  savedEmptyTitle: string;
  goToNews: string;
  sectionFailedTitle: string;
  sectionFailedBody: string;
  sectionLockedTitle: string;
  retry: string;
  noSpecialtyTitle: string;
  pendingTitle: string;
  scenario: string;
  source: string;
  cpd: string;
  loadingTitle: string;
  signInTitle: string;
  signInBody: string;
  forbiddenTitle: string;
  forbiddenBody: string;
  errorTitle: string;
  errorBody: string;
};

export const myhubCopy: Record<LanguageCode, MyhubCopy> = {
  en: {
    tabs: ["Today", "News", "Board Exams", "Clinical Cases", "Congress & CME", "Saved"],
    sections: "MyHub sections",
    specialty: "Professional specialty",
    status: "Profile status",
    none: "Not confirmed",
    verified: "Verified",
    pending: "Pending verification",
    change: "Requested change awaiting review",
    companion: "Your specialty-led professional companion",
    description: "Evidence, cases and professional learning anchored to your confirmed specialty.",
    progressLabel: "Learning progress",
    streak: "Day streak",
    accuracy: "Accuracy",
    lastActivity: "Last activity",
    learningItems: "Learning items",
    learningItemsHint: "Across news, questions, cases and events",
    unreadJournals: "Unread journals",
    unreadJournalsHint: "Journals in your feed: {total}",
    completedCases: "Completed cases",
    completedCasesHint: "Clinical cases in your feed: {total}",
    questionsAnswered: "Questions answered",
    correctHint: "Correct: {count}",
    kindJournal: "Journal",
    kindQuestion: "Board question",
    kindCase: "Clinical case",
    kindEvent: "Event",
    evidence: "Evidence {level}",
    evidenceLevel: "Evidence level",
    studyDesign: "Study design",
    sampleSize: "Sample size",
    level: "Level {level}",
    week: "Week {week}",
    difficulty: { basic: "Basic", intermediate: "Intermediate", advanced: "Advanced" },
    caseTypes: {
      diagnosis: "Diagnosis",
      diagnostic: "Diagnosis",
      diagnostic_puzzle: "Diagnostic puzzle",
      differential_diagnosis: "Differential diagnosis",
      management: "Management",
      treatment: "Treatment",
      rehabilitation: "Rehabilitation",
      emergency: "Emergency",
      prognosis: "Prognosis",
    },
    eventTypes: {
      congress: "Congress",
      conference: "Conference",
      webinar: "Webinar",
      course: "Course",
      workshop: "Workshop",
      school: "School",
      symposium: "Symposium",
      seminar: "Seminar",
      masterclass: "Masterclass",
      grant: "Grant",
    },
    online: "Online",
    inPerson: "In person",
    read: "Read",
    unread: "Unread",
    retracted: "Retracted",
    saved: "Saved",
    answered: "Answered",
    unanswered: "Unanswered",
    available: "Available",
    completed: "Completed",
    review: "To review",
    registrationOpen: "Registration open",
    registrationMissing: "No registration link",
    filterLabel: "Filter",
    filters: { unread: "Unread", saved: "Saved", unanswered: "Unanswered", answered: "Answered", available: "Available", completed: "Completed" },
    all: "All",
    searchPlaceholder: "Search this section",
    todayReading: "Today's reading",
    todayReadingHint: "Fresh evidence for your specialty",
    todayQuestion: "Question of the day",
    todayQuestionHint: "One board-style question to stay sharp",
    todayCase: "Clinical case of the week",
    todayCaseHint: "Work it through, then compare with the reasoning",
    todayEvent: "Upcoming event",
    todayEventHint: "Congresses and CME for your specialty",
    boardsIntro: "Board-style questions with a graded answer and an explanation.",
    savedIntro: "Articles you kept to read again.",
    emptyNews: "No news yet",
    emptyBoards: "No board questions yet",
    emptyCases: "No clinical cases yet",
    emptyCme: "No upcoming events",
    savedEmptyTitle: "No saved articles",
    goToNews: "Go to News",
    sectionFailedTitle: "This section could not be loaded",
    sectionFailedBody: "Nothing was shown in its place. Try again in a moment.",
    sectionLockedTitle: "Opens after verification",
    retry: "Try again",
    noSpecialtyTitle: "Your specialty is not recorded",
    pendingTitle: "Your specialty is being confirmed",
    scenario: "Scenario",
    source: "Source",
    cpd: "{count} CPD",
    loadingTitle: "Loading professional learning.",
    signInTitle: "MyHub is protected.",
    signInBody: "Sign in before specialty-matched professional learning is requested.",
    forbiddenTitle: "MyHub is available to verified doctors.",
    forbiddenBody: "Your current role cannot open doctor-scoped professional learning.",
    errorTitle: "Professional learning could not be loaded.",
    errorBody: "The education service is temporarily unavailable. Try again later.",
  },
  uz: {
    tabs: ["Bugun", "Yangiliklar", "Malaka savollari", "Klinik holatlar", "Kongress va taʼlim", "Saqlangan"],
    sections: "MyHub boʻlimlari",
    specialty: "Kasbiy mutaxassislik",
    status: "Profil holati",
    none: "Tasdiqlanmagan",
    verified: "Tasdiqlangan",
    pending: "Tasdiqlash kutilmoqda",
    change: "Oʻzgartirish soʻrovi koʻrib chiqilmoqda",
    companion: "Mutaxassisligingizga mos kasbiy hamroh",
    description: "Tasdiqlangan mutaxassisligingizga mos dalillar, klinik holatlar va kasbiy taʼlim.",
    progressLabel: "Oʻqish natijalari",
    streak: "Ketma-ket kunlar",
    accuracy: "Aniqlik",
    lastActivity: "Oxirgi faollik",
    learningItems: "Taʼlim materiallari",
    learningItemsHint: "Yangilik, savol, holat va tadbirlar",
    unreadJournals: "Oʻqilmagan jurnallar",
    unreadJournalsHint: "Lentadagi jurnallar: {total}",
    completedCases: "Tugallangan holatlar",
    completedCasesHint: "Lentadagi klinik holatlar: {total}",
    questionsAnswered: "Javob berilgan savollar",
    correctHint: "Toʻgʻri: {count}",
    kindJournal: "Jurnal",
    kindQuestion: "Malaka savoli",
    kindCase: "Klinik holat",
    kindEvent: "Tadbir",
    evidence: "Dalil {level}",
    evidenceLevel: "Dalil darajasi",
    studyDesign: "Tadqiqot turi",
    sampleSize: "Tanlanma hajmi",
    level: "Daraja {level}",
    week: "{week}-hafta",
    difficulty: { basic: "Boshlangʻich", intermediate: "Oʻrta", advanced: "Yuqori" },
    caseTypes: {
      diagnosis: "Tashxis",
      diagnostic: "Tashxis",
      diagnostic_puzzle: "Tashxis jumbogʻi",
      differential_diagnosis: "Differensial tashxis",
      management: "Davolash taktikasi",
      treatment: "Davolash",
      rehabilitation: "Reabilitatsiya",
      emergency: "Shoshilinch holat",
      prognosis: "Prognoz",
    },
    eventTypes: {
      congress: "Kongress",
      conference: "Konferensiya",
      webinar: "Vebinar",
      course: "Kurs",
      workshop: "Amaliy mashgʻulot",
      school: "Maktab",
      symposium: "Simpozium",
      seminar: "Seminar",
      masterclass: "Mahorat darsi",
      grant: "Grant",
    },
    online: "Onlayn",
    inPerson: "Yuzma-yuz",
    read: "Oʻqilgan",
    unread: "Oʻqilmagan",
    retracted: "Bekor qilingan",
    saved: "Saqlangan",
    answered: "Javob berilgan",
    unanswered: "Javobsiz",
    available: "Mavjud",
    completed: "Tugallangan",
    review: "Qayta koʻrish",
    registrationOpen: "Roʻyxat ochiq",
    registrationMissing: "Havola berilmagan",
    filterLabel: "Saralash",
    filters: { unread: "Oʻqilmagan", saved: "Saqlangan", unanswered: "Javobsiz", answered: "Javob berilgan", available: "Mavjud", completed: "Tugallangan" },
    all: "Barchasi",
    searchPlaceholder: "Boʻlim ichida qidirish",
    todayReading: "Bugungi oʻqish",
    todayReadingHint: "Mutaxassisligingiz boʻyicha yangi dalillar",
    todayQuestion: "Kun savoli",
    todayQuestionHint: "Bilimni charxlash uchun bitta malaka savoli",
    todayCase: "Hafta klinik holati",
    todayCaseHint: "Yechib koʻring, soʻng izoh bilan solishtiring",
    todayEvent: "Yaqinlashayotgan tadbir",
    todayEventHint: "Mutaxassisligingiz boʻyicha kongress va malaka oshirish",
    boardsIntro: "Baholanadigan javob va izohli malaka imtihoni savollari.",
    savedIntro: "Qayta oʻqish uchun saqlab qoʻygan maqolalaringiz.",
    emptyNews: "Hozircha yangilik yoʻq",
    emptyBoards: "Hozircha malaka savollari yoʻq",
    emptyCases: "Hozircha klinik holatlar yoʻq",
    emptyCme: "Yaqin orada tadbir yoʻq",
    savedEmptyTitle: "Saqlangan maqolalar yoʻq",
    goToNews: "Yangiliklarga oʻtish",
    sectionFailedTitle: "Bu boʻlimni yuklab boʻlmadi",
    sectionFailedBody: "Uning oʻrniga hech narsa koʻrsatilmadi. Birozdan soʻng qayta urinib koʻring.",
    sectionLockedTitle: "Tasdiqlangandan soʻng ochiladi",
    retry: "Qayta urinish",
    noSpecialtyTitle: "Mutaxassislik koʻrsatilmagan",
    pendingTitle: "Mutaxassisligingiz tasdiqlanmoqda",
    scenario: "Vaziyat",
    source: "Manba",
    cpd: "{count} CPD",
    loadingTitle: "Kasbiy taʼlim yuklanmoqda.",
    signInTitle: "MyHub himoyalangan.",
    signInBody: "Mutaxassislikka mos kasbiy taʼlim soʻralishidan oldin tizimga kiring.",
    forbiddenTitle: "MyHub tasdiqlangan shifokorlar uchun.",
    forbiddenBody: "Joriy rolingiz shifokorga moʻljallangan kasbiy taʼlimni ocha olmaydi.",
    errorTitle: "Kasbiy taʼlimni yuklab boʻlmadi.",
    errorBody: "Taʼlim xizmati vaqtincha mavjud emas. Keyinroq qayta urinib koʻring.",
  },
  ru: {
    tabs: ["Сегодня", "Новости", "Экзаменационные вопросы", "Клинические случаи", "Конгрессы и обучение", "Сохранённое"],
    sections: "Разделы MyHub",
    specialty: "Профессиональная специальность",
    status: "Статус профиля",
    none: "Не подтверждена",
    verified: "Подтверждена",
    pending: "Ожидает подтверждения",
    change: "Запрос на изменение рассматривается",
    companion: "Профессиональный помощник по вашей специальности",
    description: "Доказательства, клинические случаи и обучение по вашей подтверждённой специальности.",
    progressLabel: "Прогресс обучения",
    streak: "Дней подряд",
    accuracy: "Точность",
    lastActivity: "Последняя активность",
    learningItems: "Учебные материалы",
    learningItemsHint: "Новости, вопросы, случаи и мероприятия",
    unreadJournals: "Непрочитанные журналы",
    unreadJournalsHint: "Журналов в ленте: {total}",
    completedCases: "Завершённые случаи",
    completedCasesHint: "Клинических случаев в ленте: {total}",
    questionsAnswered: "Отвеченные вопросы",
    correctHint: "Верных: {count}",
    kindJournal: "Журнал",
    kindQuestion: "Экзаменационный вопрос",
    kindCase: "Клинический случай",
    kindEvent: "Мероприятие",
    evidence: "Доказательность {level}",
    evidenceLevel: "Уровень доказательности",
    studyDesign: "Дизайн исследования",
    sampleSize: "Размер выборки",
    level: "Уровень {level}",
    week: "Неделя {week}",
    difficulty: { basic: "Базовый", intermediate: "Средний", advanced: "Продвинутый" },
    caseTypes: {
      diagnosis: "Диагностика",
      diagnostic: "Диагностика",
      diagnostic_puzzle: "Диагностическая задача",
      differential_diagnosis: "Дифференциальная диагностика",
      management: "Тактика ведения",
      treatment: "Лечение",
      rehabilitation: "Реабилитация",
      emergency: "Неотложное состояние",
      prognosis: "Прогноз",
    },
    eventTypes: {
      congress: "Конгресс",
      conference: "Конференция",
      webinar: "Вебинар",
      course: "Курс",
      workshop: "Практикум",
      school: "Школа",
      symposium: "Симпозиум",
      seminar: "Семинар",
      masterclass: "Мастер-класс",
      grant: "Грант",
    },
    online: "Онлайн",
    inPerson: "Очно",
    read: "Прочитано",
    unread: "Не прочитано",
    retracted: "Отозвано",
    saved: "Сохранено",
    answered: "Отвечен",
    unanswered: "Без ответа",
    available: "Доступен",
    completed: "Завершён",
    review: "На повторение",
    registrationOpen: "Регистрация открыта",
    registrationMissing: "Нет ссылки",
    filterLabel: "Фильтр",
    filters: { unread: "Непрочитанные", saved: "Сохранённые", unanswered: "Без ответа", answered: "С ответом", available: "Доступные", completed: "Завершённые" },
    all: "Все",
    searchPlaceholder: "Поиск в разделе",
    todayReading: "Чтение на сегодня",
    todayReadingHint: "Свежие данные по вашей специальности",
    todayQuestion: "Вопрос дня",
    todayQuestionHint: "Один экзаменационный вопрос для тренировки",
    todayCase: "Клинический случай недели",
    todayCaseHint: "Разберите случай и сверьтесь с объяснением",
    todayEvent: "Ближайшее мероприятие",
    todayEventHint: "Конгрессы и НМО по вашей специальности",
    boardsIntro: "Вопросы в формате экзамена: проверка ответа и объяснение.",
    savedIntro: "Статьи, которые вы отложили, чтобы перечитать.",
    emptyNews: "Новостей пока нет",
    emptyBoards: "Экзаменационных вопросов пока нет",
    emptyCases: "Клинических случаев пока нет",
    emptyCme: "Ближайших мероприятий нет",
    savedEmptyTitle: "Сохранённых статей нет",
    goToNews: "Перейти к новостям",
    sectionFailedTitle: "Не удалось загрузить раздел",
    sectionFailedBody: "Вместо него ничего не подставлено. Повторите попытку чуть позже.",
    sectionLockedTitle: "Откроется после подтверждения",
    retry: "Повторить",
    noSpecialtyTitle: "Специальность не указана",
    pendingTitle: "Специальность подтверждается",
    scenario: "Клиническая ситуация",
    source: "Источник",
    cpd: "{count} CPD",
    loadingTitle: "Загружается профессиональное обучение.",
    signInTitle: "MyHub защищён.",
    signInBody: "Войдите, прежде чем запрашивать профессиональные материалы по специальности.",
    forbiddenTitle: "MyHub доступен подтверждённым врачам.",
    forbiddenBody: "Ваша текущая роль не может открыть профессиональное обучение для врача.",
    errorTitle: "Не удалось загрузить профессиональное обучение.",
    errorBody: "Сервис обучения временно недоступен. Повторите попытку позже.",
  },
  "uz-Cyrl": {
    tabs: ["Бугун", "Янгиликлар", "Малака саволлари", "Клиник ҳолатлар", "Конгресс ва таълим", "Сақланган"],
    sections: "MyHub бўлимлари",
    specialty: "Касбий мутахассислик",
    status: "Профил ҳолати",
    none: "Тасдиқланмаган",
    verified: "Тасдиқланган",
    pending: "Тасдиқлаш кутилмоқда",
    change: "Ўзгартириш сўрови кўриб чиқилмоқда",
    companion: "Мутахассислигингизга мос касбий ҳамроҳ",
    description: "Тасдиқланган мутахассислигингизга мос далиллар, клиник ҳолатлар ва касбий таълим.",
    progressLabel: "Ўқиш натижалари",
    streak: "Кетма-кет кунлар",
    accuracy: "Аниқлик",
    lastActivity: "Охирги фаоллик",
    learningItems: "Таълим материаллари",
    learningItemsHint: "Янгилик, савол, ҳолат ва тадбирлар",
    unreadJournals: "Ўқилмаган журналлар",
    unreadJournalsHint: "Лентадаги журналлар: {total}",
    completedCases: "Тугалланган ҳолатлар",
    completedCasesHint: "Лентадаги клиник ҳолатлар: {total}",
    questionsAnswered: "Жавоб берилган саволлар",
    correctHint: "Тўғри: {count}",
    kindJournal: "Журнал",
    kindQuestion: "Малака саволи",
    kindCase: "Клиник ҳолат",
    kindEvent: "Тадбир",
    evidence: "Далил {level}",
    evidenceLevel: "Далил даражаси",
    studyDesign: "Тадқиқот тури",
    sampleSize: "Танланма ҳажми",
    level: "Даража {level}",
    week: "{week}-ҳафта",
    difficulty: { basic: "Бошланғич", intermediate: "Ўрта", advanced: "Юқори" },
    caseTypes: {
      diagnosis: "Ташхис",
      diagnostic: "Ташхис",
      diagnostic_puzzle: "Ташхис жумбоғи",
      differential_diagnosis: "Дифференциал ташхис",
      management: "Даволаш тактикаси",
      treatment: "Даволаш",
      rehabilitation: "Реабилитация",
      emergency: "Шошилинч ҳолат",
      prognosis: "Прогноз",
    },
    eventTypes: {
      congress: "Конгресс",
      conference: "Конференция",
      webinar: "Вебинар",
      course: "Курс",
      workshop: "Амалий машғулот",
      school: "Мактаб",
      symposium: "Симпозиум",
      seminar: "Семинар",
      masterclass: "Маҳорат дарси",
      grant: "Грант",
    },
    online: "Онлайн",
    inPerson: "Юзма-юз",
    read: "Ўқилган",
    unread: "Ўқилмаган",
    retracted: "Бекор қилинган",
    saved: "Сақланган",
    answered: "Жавоб берилган",
    unanswered: "Жавобсиз",
    available: "Мавжуд",
    completed: "Тугалланган",
    review: "Қайта кўриш",
    registrationOpen: "Рўйхат очиқ",
    registrationMissing: "Ҳавола берилмаган",
    filterLabel: "Саралаш",
    filters: { unread: "Ўқилмаган", saved: "Сақланган", unanswered: "Жавобсиз", answered: "Жавоб берилган", available: "Мавжуд", completed: "Тугалланган" },
    all: "Барчаси",
    searchPlaceholder: "Бўлим ичида қидириш",
    todayReading: "Бугунги ўқиш",
    todayReadingHint: "Мутахассислигингиз бўйича янги далиллар",
    todayQuestion: "Кун саволи",
    todayQuestionHint: "Билимни чархлаш учун битта малака саволи",
    todayCase: "Ҳафта клиник ҳолати",
    todayCaseHint: "Ечиб кўринг, сўнг изоҳ билан солиштиринг",
    todayEvent: "Яқинлашаётган тадбир",
    todayEventHint: "Мутахассислигингиз бўйича конгресс ва малака ошириш",
    boardsIntro: "Баҳоланадиган жавоб ва изоҳли малака имтиҳони саволлари.",
    savedIntro: "Қайта ўқиш учун сақлаб қўйган мақолаларингиз.",
    emptyNews: "Ҳозирча янгилик йўқ",
    emptyBoards: "Ҳозирча малака саволлари йўқ",
    emptyCases: "Ҳозирча клиник ҳолатлар йўқ",
    emptyCme: "Яқин орада тадбир йўқ",
    savedEmptyTitle: "Сақланган мақолалар йўқ",
    goToNews: "Янгиликларга ўтиш",
    sectionFailedTitle: "Бу бўлимни юклаб бўлмади",
    sectionFailedBody: "Унинг ўрнига ҳеч нарса кўрсатилмади. Бироздан сўнг қайта уриниб кўринг.",
    sectionLockedTitle: "Тасдиқлангандан сўнг очилади",
    retry: "Қайта уриниш",
    noSpecialtyTitle: "Мутахассислик кўрсатилмаган",
    pendingTitle: "Мутахассислигингиз тасдиқланмоқда",
    scenario: "Вазият",
    source: "Манба",
    cpd: "{count} CPD",
    loadingTitle: "Касбий таълим юкланмоқда.",
    signInTitle: "MyHub ҳимояланган.",
    signInBody: "Мутахассисликка мос касбий таълим сўралишидан олдин тизимга киринг.",
    forbiddenTitle: "MyHub тасдиқланган шифокорлар учун.",
    forbiddenBody: "Жорий ролингиз шифокорга мўлжалланган касбий таълимни оча олмайди.",
    errorTitle: "Касбий таълимни юклаб бўлмади.",
    errorBody: "Таълим хизмати вақтинча мавжуд эмас. Кейинроқ қайта уриниб кўринг.",
  },
};
