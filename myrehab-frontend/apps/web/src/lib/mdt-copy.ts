import type { LanguageCode } from "@/lib/i18n";
import { counter, type CountFn } from "@/lib/i18n/counted";

/**
 * The MDT case-conference workspace (doctor-mdt-gate.tsx,
 * mdt-patient-record.tsx, mdt-video-call.tsx): the words the rebuilt layout
 * added. Everything the page already said keeps its own corpus key.
 */
export type MdtCopy = {
  /** One line under the shell title. */
  lead: string;
  /** Queue group headings. */
  groupLive: string;
  groupToday: string;
  groupUpcoming: string;
  /** "3 doctors" on a queue item. */
  participants: CountFn;
  /** Empty queue: the sentence under the title. */
  queueEmptyBody: string;
  /** The main area before a case is opened. */
  noCaseTitle: string;
  noCaseBody: string;
  nextUp: string;
  openCase: string;
  howTitle: string;
  how: readonly [string, string][];
  /** Case header. */
  jumpToPacket: string;
  sharedScope: string;
  sourceScope: string;
  caseLoading: string;
  /** Participants card. */
  organiser: string;
  noMoreDoctors: string;
  otherClinic: string;
  selected: string;
  /** Session record card. */
  sessionRecordDesc: string;
  tabRecommendation: string;
  tabStance: string;
  tabProposal: string;
  assessment: string;
  recommendation: string;
  rationale: string;
  confidence: string;
  planChange: string;
  decision: string;
  decisionNone: string;
  decisionNeeded: string;
  stance: string;
  actionItem: string;
  owner: string;
  ownerMe: string;
  dueDate: string;
  clinicalReason: string;
  impact: string;
  impactHint: string;
  /** Proposal status the corpus has no term for. */
  pendingApproval: string;
  /** Create drawer. */
  createDesc: string;
  createNeeds: string;
  draft: string;
  inviteHint: string;
  noDoctors: string;
  /** Access modal. */
  accessDesc: string;
  /** Mutation failure toast title. */
  actionFailed: string;
  /** Record. */
  recordWithheldTitle: string;
  medication: string;
  dose: string;
  frequency: string;
  indication: string;
  test: string;
  result: string;
  range: string;
  collected: string;
  recorded: string;
  spo2: string;
  exercise: string;
  phase: string;
  load: string;
  planStatus: string;
  clinicalFields: string;
  /** Call. */
  callNotOpen: string;
  dismiss: string;
};

export const mdtCopy: Record<LanguageCode, MdtCopy> = {
  en: {
    lead: "Case conferences you lead or were invited to. Open a case to read the patient's record, discuss it and record the decision.",
    groupLive: "Live now",
    groupToday: "Today",
    groupUpcoming: "Upcoming",
    participants: counter("en", { one: "{n} doctor", other: "{n} doctors" }),
    queueEmptyBody: "Create a case conference to bring a patient's case to other doctors.",
    noCaseTitle: "Open a case from the list",
    noCaseBody: "Its patient record, discussion and decisions open here. Nothing is read from the record until you open the case.",
    nextUp: "Next conference",
    openCase: "Open the case",
    howTitle: "How a case conference runs",
    how: [
      ["Read the case", "The clinical question, the referral and the patient's record, as the case shares it."],
      ["Discuss", "Each specialist records an assessment and a recommendation."],
      ["Decide", "Decisions get an owner and a deadline; each doctor records a stance."],
      ["Change the plan", "An approved proposal becomes a new plan version for clinician review."],
    ],
    jumpToPacket: "Case packet",
    sharedScope: "Shared with the team",
    sourceScope: "Source",
    caseLoading: "Loading the case…",
    organiser: "Organiser",
    noMoreDoctors: "Every eligible doctor is already on this case.",
    otherClinic: "Other clinic",
    selected: "{count} selected",
    sessionRecordDesc: "What you add here is saved to this case's record.",
    tabRecommendation: "Recommendation",
    tabStance: "Stance and actions",
    tabProposal: "Plan change",
    assessment: "Assessment",
    recommendation: "Recommendation",
    rationale: "Rationale",
    confidence: "Confidence",
    planChange: "Rehab plan change",
    decision: "Decision",
    decisionNone: "Choose a decision",
    decisionNeeded: "Record a decision in this case first.",
    stance: "Your stance",
    actionItem: "Action item",
    owner: "Owner",
    ownerMe: "Me",
    dueDate: "Due",
    clinicalReason: "Clinical reason",
    impact: "Impact (JSON)",
    impactHint: "Optional. What changes in the plan, as JSON.",
    pendingApproval: "Awaiting approval",
    createDesc: "The patient, the question and the doctors to invite. Invitations go out when you create it.",
    createNeeds: "Choose a patient, write the question and the reason, and invite at least one doctor.",
    draft: "Unsaved draft",
    inviteHint: "Doctors from another clinic appear once an access request for this patient is approved.",
    noDoctors: "No doctor matches this search.",
    accessDesc: "Ask another clinic to share a patient's data for a second opinion.",
    actionFailed: "It was not saved",
    recordWithheldTitle: "The record is not shared",
    medication: "Medication",
    dose: "Dose",
    frequency: "Frequency",
    indication: "Indication",
    test: "Test",
    result: "Result",
    range: "Reference range",
    collected: "Collected",
    recorded: "Recorded",
    spo2: "SpO₂",
    exercise: "Exercise",
    phase: "Phase",
    load: "Sets × reps",
    planStatus: "Plan",
    clinicalFields: "Clinical fields",
    callNotOpen: "The call is not open",
    dismiss: "Dismiss",
  },
  uz: {
    lead: "Siz boshqaradigan yoki taklif qilingan konsiliumlar. Bemor kartasini oʻqish, muhokama qilish va qarorni qayd etish uchun holatni oching.",
    groupLive: "Hozir jonli",
    groupToday: "Bugun",
    groupUpcoming: "Yaqinlashayotgan",
    participants: counter("uz", { one: "{n} shifokor", other: "{n} shifokor" }),
    queueEmptyBody: "Bemor holatini boshqa shifokorlarga olib chiqish uchun konsilium yarating.",
    noCaseTitle: "Roʻyxatdan holatni oching",
    noCaseBody: "Bemor kartasi, muhokama va qarorlar shu yerda ochiladi. Holat ochilmaguncha kartadan hech narsa oʻqilmaydi.",
    nextUp: "Navbatdagi konsilium",
    openCase: "Holatni ochish",
    howTitle: "Konsilium qanday oʻtadi",
    how: [
      ["Holatni oʻqish", "Klinik savol, yoʻllanma va bemor kartasi — holat ruxsat bergan hajmda."],
      ["Muhokama", "Har bir mutaxassis baholash va tavsiyani qayd etadi."],
      ["Qaror", "Qarorga masʼul va muddat belgilanadi; har bir shifokor pozitsiyasini qayd etadi."],
      ["Rejani oʻzgartirish", "Tasdiqlangan taklif shifokor koʻrigi uchun rejaning yangi versiyasiga aylanadi."],
    ],
    jumpToPacket: "Klinik paket",
    sharedScope: "Jamoaga ochilgan hajm",
    sourceScope: "Manba",
    caseLoading: "Holat yuklanmoqda…",
    organiser: "Tashkilotchi",
    noMoreDoctors: "Mos keladigan barcha shifokorlar allaqachon bu holatda.",
    otherClinic: "Boshqa klinika",
    selected: "{count} ta tanlandi",
    sessionRecordDesc: "Bu yerda qoʻshilgan maʼlumot holat yozuviga saqlanadi.",
    tabRecommendation: "Tavsiya",
    tabStance: "Pozitsiya va vazifalar",
    tabProposal: "Reja oʻzgarishi",
    assessment: "Baholash",
    recommendation: "Tavsiya",
    rationale: "Asoslash",
    confidence: "Ishonch darajasi",
    planChange: "Reabilitatsiya rejasi oʻzgarishi",
    decision: "Qaror",
    decisionNone: "Qarorni tanlang",
    decisionNeeded: "Avval bu holatda qaror qayd eting.",
    stance: "Pozitsiyangiz",
    actionItem: "Vazifa",
    owner: "Masʼul",
    ownerMe: "Men",
    dueDate: "Muddat",
    clinicalReason: "Klinik sabab",
    impact: "Taʼsir (JSON)",
    impactHint: "Ixtiyoriy. Rejada nima oʻzgarishi, JSON koʻrinishida.",
    pendingApproval: "Tasdiqlash kutilmoqda",
    createDesc: "Bemor, savol va taklif qilinadigan shifokorlar. Takliflar yaratilganda yuboriladi.",
    createNeeds: "Bemorni tanlang, savol va sababni yozing, kamida bitta shifokorni taklif qiling.",
    draft: "Saqlanmagan qoralama",
    inviteHint: "Boshqa klinika shifokorlari bu bemor uchun ruxsat soʻrovi tasdiqlangach chiqadi.",
    noDoctors: "Bu qidiruvga mos shifokor yoʻq.",
    accessDesc: "Ikkinchi fikr uchun boshqa klinikadan bemor maʼlumotlarini soʻrang.",
    actionFailed: "Saqlanmadi",
    recordWithheldTitle: "Karta ulashilmagan",
    medication: "Dori",
    dose: "Doza",
    frequency: "Qabul tartibi",
    indication: "Koʻrsatma",
    test: "Tahlil",
    result: "Natija",
    range: "Meʼyor",
    collected: "Olingan",
    recorded: "Qayd etilgan",
    spo2: "SpO₂",
    exercise: "Mashq",
    phase: "Bosqich",
    load: "Yondashuv × takror",
    planStatus: "Reja",
    clinicalFields: "Klinik maydonlar",
    callNotOpen: "Qoʻngʻiroq ochiq emas",
    dismiss: "Yopish",
  },
  ru: {
    lead: "Консилиумы, которые вы ведёте или куда вас пригласили. Откройте случай, чтобы прочитать карту пациента, обсудить и записать решение.",
    groupLive: "Идёт сейчас",
    groupToday: "Сегодня",
    groupUpcoming: "Предстоящие",
    participants: counter("ru", { one: "Врачей: {n}", few: "Врачей: {n}", many: "Врачей: {n}", other: "Врачей: {n}" }),
    queueEmptyBody: "Создайте консилиум, чтобы вынести случай пациента на обсуждение с другими врачами.",
    noCaseTitle: "Откройте случай из списка",
    noCaseBody: "Карта пациента, обсуждение и решения откроются здесь. Пока случай не открыт, из карты ничего не читается.",
    nextUp: "Ближайший консилиум",
    openCase: "Открыть случай",
    howTitle: "Как проходит консилиум",
    how: [
      ["Изучить случай", "Клинический вопрос, направление и карта пациента — в объёме, который разрешает случай."],
      ["Обсудить", "Каждый специалист записывает оценку и рекомендацию."],
      ["Решить", "У решения есть ответственный и срок; каждый врач фиксирует позицию."],
      ["Изменить план", "Одобренное предложение становится новой версией плана для проверки врачом."],
    ],
    jumpToPacket: "Клинический пакет",
    sharedScope: "Доступно команде",
    sourceScope: "Источник",
    caseLoading: "Загрузка случая…",
    organiser: "Организатор",
    noMoreDoctors: "Все подходящие врачи уже участвуют в случае.",
    otherClinic: "Другая клиника",
    selected: "Выбрано: {count}",
    sessionRecordDesc: "Всё, что вы добавите здесь, сохраняется в записи случая.",
    tabRecommendation: "Рекомендация",
    tabStance: "Позиция и задачи",
    tabProposal: "Изменение плана",
    assessment: "Оценка",
    recommendation: "Рекомендация",
    rationale: "Обоснование",
    confidence: "Уверенность",
    planChange: "Изменение плана реабилитации",
    decision: "Решение",
    decisionNone: "Выберите решение",
    decisionNeeded: "Сначала запишите решение по этому случаю.",
    stance: "Ваша позиция",
    actionItem: "Задача",
    owner: "Ответственный",
    ownerMe: "Я",
    dueDate: "Срок",
    clinicalReason: "Клиническое обоснование",
    impact: "Влияние (JSON)",
    impactHint: "Необязательно. Что меняется в плане, в формате JSON.",
    pendingApproval: "Ожидает одобрения",
    createDesc: "Пациент, вопрос и приглашаемые врачи. Приглашения отправляются при создании.",
    createNeeds: "Выберите пациента, напишите вопрос и причину и пригласите хотя бы одного врача.",
    draft: "Несохранённый черновик",
    inviteHint: "Врачи другой клиники появятся после одобрения запроса доступа к этому пациенту.",
    noDoctors: "По этому запросу врачей не найдено.",
    accessDesc: "Запросите у другой клиники данные пациента для второго мнения.",
    actionFailed: "Не сохранено",
    recordWithheldTitle: "Карта не передаётся",
    medication: "Препарат",
    dose: "Доза",
    frequency: "Режим",
    indication: "Показание",
    test: "Анализ",
    result: "Результат",
    range: "Референс",
    collected: "Взят",
    recorded: "Записано",
    spo2: "SpO₂",
    exercise: "Упражнение",
    phase: "Фаза",
    load: "Подходы × повторы",
    planStatus: "План",
    clinicalFields: "Клинические поля",
    callNotOpen: "Звонок не открыт",
    dismiss: "Закрыть",
  },
  "uz-Cyrl": {
    lead: "Сиз бошқарадиган ёки таклиф қилинган консилиумлар. Бемор картасини ўқиш, муҳокама қилиш ва қарорни қайд этиш учун ҳолатни очинг.",
    groupLive: "Ҳозир жонли",
    groupToday: "Бугун",
    groupUpcoming: "Яқинлашаётган",
    participants: counter("uz-Cyrl", { one: "{n} шифокор", other: "{n} шифокор" }),
    queueEmptyBody: "Бемор ҳолатини бошқа шифокорларга олиб чиқиш учун консилиум яратинг.",
    noCaseTitle: "Рўйхатдан ҳолатни очинг",
    noCaseBody: "Бемор картаси, муҳокама ва қарорлар шу ерда очилади. Ҳолат очилмагунча картадан ҳеч нарса ўқилмайди.",
    nextUp: "Навбатдаги консилиум",
    openCase: "Ҳолатни очиш",
    howTitle: "Консилиум қандай ўтади",
    how: [
      ["Ҳолатни ўқиш", "Клиник савол, йўлланма ва бемор картаси — ҳолат рухсат берган ҳажмда."],
      ["Муҳокама", "Ҳар бир мутахассис баҳолаш ва тавсияни қайд этади."],
      ["Қарор", "Қарорга масъул ва муддат белгиланади; ҳар бир шифокор позициясини қайд этади."],
      ["Режани ўзгартириш", "Тасдиқланган таклиф шифокор кўриги учун режанинг янги версиясига айланади."],
    ],
    jumpToPacket: "Клиник пакет",
    sharedScope: "Жамоага очилган ҳажм",
    sourceScope: "Манба",
    caseLoading: "Ҳолат юкланмоқда…",
    organiser: "Ташкилотчи",
    noMoreDoctors: "Мос келадиган барча шифокорлар аллақачон бу ҳолатда.",
    otherClinic: "Бошқа клиника",
    selected: "{count} та танланди",
    sessionRecordDesc: "Бу ерда қўшилган маълумот ҳолат ёзувига сақланади.",
    tabRecommendation: "Тавсия",
    tabStance: "Позиция ва вазифалар",
    tabProposal: "Режа ўзгариши",
    assessment: "Баҳолаш",
    recommendation: "Тавсия",
    rationale: "Асослаш",
    confidence: "Ишонч даражаси",
    planChange: "Реабилитация режаси ўзгариши",
    decision: "Қарор",
    decisionNone: "Қарорни танланг",
    decisionNeeded: "Аввал бу ҳолатда қарор қайд этинг.",
    stance: "Позициянгиз",
    actionItem: "Вазифа",
    owner: "Масъул",
    ownerMe: "Мен",
    dueDate: "Муддат",
    clinicalReason: "Клиник сабаб",
    impact: "Таъсир (JSON)",
    impactHint: "Ихтиёрий. Режада нима ўзгариши, JSON кўринишида.",
    pendingApproval: "Тасдиқлаш кутилмоқда",
    createDesc: "Бемор, савол ва таклиф қилинадиган шифокорлар. Таклифлар яратилганда юборилади.",
    createNeeds: "Беморни танланг, савол ва сабабни ёзинг, камида битта шифокорни таклиф қилинг.",
    draft: "Сақланмаган қоралама",
    inviteHint: "Бошқа клиника шифокорлари бу бемор учун рухсат сўрови тасдиқлангач чиқади.",
    noDoctors: "Бу қидирувга мос шифокор йўқ.",
    accessDesc: "Иккинчи фикр учун бошқа клиникадан бемор маълумотларини сўранг.",
    actionFailed: "Сақланмади",
    recordWithheldTitle: "Карта улашилмаган",
    medication: "Дори",
    dose: "Доза",
    frequency: "Қабул тартиби",
    indication: "Кўрсатма",
    test: "Таҳлил",
    result: "Натижа",
    range: "Меъёр",
    collected: "Олинган",
    recorded: "Қайд этилган",
    spo2: "SpO₂",
    exercise: "Машқ",
    phase: "Босқич",
    load: "Ёндашув × такрор",
    planStatus: "Режа",
    clinicalFields: "Клиник майдонлар",
    callNotOpen: "Қўнғироқ очиқ эмас",
    dismiss: "Ёпиш",
  },
};
