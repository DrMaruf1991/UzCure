import type { LanguageCode } from "@/lib/i18n";

/**
 * The generation run (plan-generation-progress.tsx): the words the
 * workbench rebuild added. Everything these screens already said keeps its own
 * corpus key (`prog.*`, `composer.gen.*`) or its entry in the gate's copy table.
 */
export type PlanRunCopy = {
  /** The run card's status badge, one per state the run can be in. */
  badgeRunning: string;
  badgeReady: string;
  badgeReview: string;
  badgeHeld: string;
  badgeFailed: string;
  badgeCancelled: string;
  badgeUnavailable: string;
  /** Accessible name of the three-phase tracker. */
  phasesLabel: string;
  /** Title of the list of the server's steps. */
  stepsTitle: string;
  /** The five steps the pipeline reports, in the order it runs them. */
  stepAssess: string;
  stepRetrieve: string;
  stepAuthor: string;
  stepVerify: string;
  stepRepair: string;
  /** Under the correction step while it has not run: it is conditional. */
  stepRepairIfNeeded: string;
  /** The dial: its accessible name, the centre caption and the two legend groups. */
  dialLabel: string;
  dialCaption: string;
  dialGeneration: string;
  dialValidation: string;
  /** The last event line under the dial: "{step} — started". */
  dialStarted: string;
  dialWaiting: string;
  /** The run screen: its label over the title, and the title while it runs. */
  runEyebrow: string;
  /** Beside the status badge while the poll is reading the run live. */
  live: string;
  runTitle: string;
  /** The facts under the dial, each read from the job row. */
  /** When the doctor requested the plan (the durable admission), and when the attempt now running started. */
  factRequested: string;
  factStarted: string;
  factAttemptStarted: string;
  factFinished: string;
  factRecovered: string;
  /** The stages card and the durations bar. */
  stagesTitle: string;
  timingsLabel: string;
  /** The clinical-validation card. */
  valPending: string;
  valRunning: string;
  valDone: string;
  valNote: string;
  verdictProceed: string;
  verdictCaution: string;
  verdictContraindicated: string;
  verdictInsufficient: string;
  verdictEvidence: string;
  verdictTechnical: string;
  /** A backgrounded run: the card that stands in for it on the page. */
  backgroundTitle: string;
  backgroundBody: string;
  restore: string;
};

export const planRunCopy: Record<LanguageCode, PlanRunCopy> = {
  en: {
    badgeRunning: "In progress",
    badgeReady: "Ready",
    badgeReview: "Needs your decision",
    badgeHeld: "Held",
    badgeFailed: "Not completed",
    badgeCancelled: "Cancelled",
    badgeUnavailable: "Unavailable",
    phasesLabel: "Generation phases",
    stepsTitle: "Steps of this run",
    stepAssess: "Reading the case and checking safety",
    stepRetrieve: "Retrieving the supporting evidence",
    stepAuthor: "Writing the individualised plan",
    stepVerify: "Checking the plan against its evidence",
    stepRepair: "Correcting what the check rejected",
    stepRepairIfNeeded: "Runs only if the check rejects part of the plan",
    dialLabel: "Generation steps completed",
    dialCaption: "steps completed",
    dialGeneration: "Generation",
    dialValidation: "Clinical validation",
    dialStarted: "started",
    dialWaiting: "Waiting for the server to start the run",
    runEyebrow: "Plan generation",
    live: "Live",
    runTitle: "Generating the rehabilitation plan",
    factRequested: "Requested",
    factStarted: "Started",
    factAttemptStarted: "Current attempt started",
    factFinished: "Finished",
    factRecovered: "Continued after an interruption",
    stagesTitle: "Stages",
    timingsLabel: "Stage durations",
    valPending: "Not started — begins after generation",
    valRunning: "In progress",
    valDone: "Checks completed",
    valNote: "Generated is not validated: the plan still needs your review before anything reaches the patient.",
    verdictProceed: "Proceed",
    verdictCaution: "With caution",
    verdictContraindicated: "Contraindicated — do not send",
    verdictInsufficient: "Insufficient information",
    verdictEvidence: "Evidence unavailable",
    verdictTechnical: "Stopped for a technical reason",
    backgroundTitle: "The plan is being generated in the background",
    backgroundBody: "You can leave this screen open. A finished plan opens here by itself.",
    restore: "Show progress",
  },
  uz: {
    badgeRunning: "Jarayonda",
    badgeReady: "Tayyor",
    badgeReview: "Qaroringiz kerak",
    badgeHeld: "Toʻxtatildi",
    badgeFailed: "Yakunlanmadi",
    badgeCancelled: "Bekor qilindi",
    badgeUnavailable: "Mavjud emas",
    phasesLabel: "Yaratish bosqichlari",
    stepsTitle: "Yaratish qadamlari",
    stepAssess: "Holatni oʻqish va xavfsizlikni tekshirish",
    stepRetrieve: "Tegishli dalillarni izlash",
    stepAuthor: "Individual rejani yozish",
    stepVerify: "Rejani dalillar bilan solishtirish",
    stepRepair: "Tekshiruv rad etgan qismni tuzatish",
    stepRepairIfNeeded: "Faqat tekshiruv rejaning bir qismini rad etsa bajariladi",
    dialLabel: "Bajarilgan yaratish qadamlari",
    dialCaption: "qadam bajarildi",
    dialGeneration: "Yaratish",
    dialValidation: "Klinik tekshiruv",
    dialStarted: "boshlandi",
    dialWaiting: "Server jarayonni boshlashi kutilmoqda",
    runEyebrow: "Reja generatsiyasi",
    live: "Jonli",
    runTitle: "Reabilitatsiya rejasi yaratilmoqda",
    factRequested: "Soʻralgan",
    factStarted: "Boshlandi",
    factAttemptStarted: "Joriy urinish boshlandi",
    factFinished: "Yakunlandi",
    factRecovered: "Uzilishdan soʻng davom ettirildi",
    stagesTitle: "Bosqichlar",
    timingsLabel: "Bosqichlar davomiyligi",
    valPending: "Boshlanmagan — generatsiyadan keyin",
    valRunning: "Bajarilmoqda",
    valDone: "Tekshiruvlar yakunlandi",
    valNote: "«Yaratilgan» «tasdiqlangan» degani emas: bemorga biror narsa yetib borishidan oldin reja sizning koʻrigingizni talab qiladi.",
    verdictProceed: "Davom etish mumkin",
    verdictCaution: "Ehtiyotkorlik bilan",
    verdictContraindicated: "Qarshi koʻrsatma — yubormang",
    verdictInsufficient: "Maʼlumot yetarli emas",
    verdictEvidence: "Dalillar mavjud emas",
    verdictTechnical: "Texnik sabab bilan toʻxtatildi",
    backgroundTitle: "Reja fonda yaratilmoqda",
    backgroundBody: "Bu ekranni ochiq qoldirishingiz mumkin. Tayyor reja shu yerda oʻzi ochiladi.",
    restore: "Jarayonni koʻrsatish",
  },
  ru: {
    badgeRunning: "Выполняется",
    badgeReady: "Готов",
    badgeReview: "Нужно ваше решение",
    badgeHeld: "Остановлено",
    badgeFailed: "Не завершено",
    badgeCancelled: "Отменено",
    badgeUnavailable: "Недоступно",
    phasesLabel: "Этапы создания",
    stepsTitle: "Шаги создания",
    stepAssess: "Чтение случая и проверка безопасности",
    stepRetrieve: "Поиск подтверждающих доказательств",
    stepAuthor: "Составление индивидуального плана",
    stepVerify: "Сверка плана с доказательствами",
    stepRepair: "Исправление отклонённого проверкой",
    stepRepairIfNeeded: "Выполняется, только если проверка отклонит часть плана",
    dialLabel: "Выполненные шаги создания",
    dialCaption: "шагов выполнено",
    dialGeneration: "Создание",
    dialValidation: "Клиническая проверка",
    dialStarted: "начат",
    dialWaiting: "Ожидание запуска на сервере",
    runEyebrow: "Генерация плана",
    live: "Онлайн",
    runTitle: "Создаётся план реабилитации",
    factRequested: "Запрошено",
    factStarted: "Начато",
    factAttemptStarted: "Текущая попытка начата",
    factFinished: "Завершено",
    factRecovered: "Продолжено после перерыва",
    stagesTitle: "Этапы",
    timingsLabel: "Длительность этапов",
    valPending: "Не начата — после генерации",
    valRunning: "Выполняется",
    valDone: "Проверки завершены",
    valNote: "«Создан» не значит «проверен»: до того как что-либо попадёт к пациенту, план должен проверить врач.",
    verdictProceed: "Можно продолжать",
    verdictCaution: "С осторожностью",
    verdictContraindicated: "Противопоказано — не отправлять",
    verdictInsufficient: "Недостаточно данных",
    verdictEvidence: "Доказательства недоступны",
    verdictTechnical: "Остановлено по технической причине",
    backgroundTitle: "План создаётся в фоновом режиме",
    backgroundBody: "Этот экран можно оставить открытым. Готовый план откроется здесь сам.",
    restore: "Показать ход",
  },
  "uz-Cyrl": {
    badgeRunning: "Жараёнда",
    badgeReady: "Тайёр",
    badgeReview: "Қарорингиз керак",
    badgeHeld: "Тўхтатилди",
    badgeFailed: "Якунланмади",
    badgeCancelled: "Бекор қилинди",
    badgeUnavailable: "Мавжуд эмас",
    phasesLabel: "Яратиш босқичлари",
    stepsTitle: "Яратиш қадамлари",
    stepAssess: "Ҳолатни ўқиш ва хавфсизликни текшириш",
    stepRetrieve: "Тегишли далилларни излаш",
    stepAuthor: "Индивидуал режани ёзиш",
    stepVerify: "Режани далиллар билан солиштириш",
    stepRepair: "Текширув рад этган қисмни тузатиш",
    stepRepairIfNeeded: "Фақат текширув режанинг бир қисмини рад этса бажарилади",
    dialLabel: "Бажарилган яратиш қадамлари",
    dialCaption: "қадам бажарилди",
    dialGeneration: "Яратиш",
    dialValidation: "Клиник текширув",
    dialStarted: "бошланди",
    dialWaiting: "Сервер жараённи бошлаши кутилмоқда",
    runEyebrow: "Режа генерацияси",
    live: "Жонли",
    runTitle: "Реабилитация режаси яратилмоқда",
    factRequested: "Сўралган",
    factStarted: "Бошланди",
    factAttemptStarted: "Жорий уриниш бошланди",
    factFinished: "Якунланди",
    factRecovered: "Узилишдан сўнг давом эттирилди",
    stagesTitle: "Босқичлар",
    timingsLabel: "Босқичлар давомийлиги",
    valPending: "Бошланмаган — генерациядан кейин",
    valRunning: "Бажарилмоқда",
    valDone: "Текширувлар якунланди",
    valNote: "«Яратилган» «тасдиқланган» дегани эмас: беморга бирор нарса етиб боришидан олдин режа сизнинг кўригингизни талаб қилади.",
    verdictProceed: "Давом этиш мумкин",
    verdictCaution: "Эҳтиёткорлик билан",
    verdictContraindicated: "Қарши кўрсатма — юборманг",
    verdictInsufficient: "Маълумот етарли эмас",
    verdictEvidence: "Далиллар мавжуд эмас",
    verdictTechnical: "Техник сабаб билан тўхтатилди",
    backgroundTitle: "Режа фонда яратилмоқда",
    backgroundBody: "Бу экранни очиқ қолдиришингиз мумкин. Тайёр режа шу ерда ўзи очилади.",
    restore: "Жараённи кўрсатиш",
  },
};
