import type { LanguageCode } from "@/lib/i18n";
import { counter } from "@/lib/i18n/counted";

/* Every count below is a counted message (lib/i18n/counted.ts, root CG): the
   private Russian `ruCountForm` and the English `n === 1 ? "" : "s"` rules
   this file kept are gone. */

/**
 * Copy for the rebuilt Today command center, one record per §2/§4-§6/§28
 * section. Kept as a plain per-language object — like `doctorTodayCopy` in
 * `lib/workspace-copy.ts` — rather than corpus keys, because this is a wholly
 * new composition with no existing translated strings to reuse, and every
 * string below needs to be reviewed together as one screen's vocabulary.
 */
export type TodayCopy = typeof en;

const en = {
  loading: "Loading your clinical queue…",
  errorTitle: "Today's queue could not be loaded",
  errorDescription: "Your patients' data has not changed. Retry, or open Patients to work from the directory instead.",
  retry: "Retry",
  rosterErrorDescription: "Your assigned-patients list could not be loaded. Retry, or open the patient directory directly.",
  criticalBanner: counter("en", { one: "{n} unacknowledged critical item needs your attention first.", other: "{n} unacknowledged critical items need your attention first." }),
  // Compact form for the always-mounted period-row badge — visible text is
  // just the count, `criticalBanner`'s full sentence stays available for
  // screen readers (see doctor-today.tsx). Keeping both instead of reserving
  // a permanent full-sentence banner slot removed the ~92px of dead space
  // the ROOT-TRUTH review measured above Needs Attention Now.
  criticalBadge: counter("en", { one: "{n} critical", other: "{n} critical" }),
  patient: "Patient",
  unknownPatient: (id: number | string) => `Patient #${id}`,
  notRecorded: "Not recorded",
  openChart: "Open Patient 360",
  reviewPlan: "Review plan",
  openInbox: "Open in Inbox",
  // "MDT" stays English as the menu label; only the verb around it is
  // translated in ru/uz/uz-Cyrl, so the action text and the menu item it
  // opens name the same thing.
  openMdt: "Open MDT",
  openNews: "Open MyHub",
  waiting: "Waiting",
  escalated: "Escalated to you",
  requiredAction: { review_and_act: "Review and act", review: "Review", read: "Read" } as Record<string, string>,
  // Both legacy notification-priority values (critical/high/normal/low) and the
  // canonical RehabPlan.risk_level taxonomy (no_risk/low_risk/moderate_risk/
  // high_risk, app/domain/plan/lifecycle.py RiskLevel) must resolve to a
  // translated label — a raw enum code shown to a doctor is a defect, not a
  // cosmetic gap.
  severity: {
    critical: "Critical", high: "High", normal: "Normal", low: "Low",
    no_risk: "No risk", low_risk: "Low risk", moderate_risk: "Moderate risk", high_risk: "High risk",
  } as Record<string, string>,
  waitingUnits: { hour: "h", day: "d" },
  // Own translated relative-time strings, not `Intl.RelativeTimeFormat`.
  // Chrome ships no relative-time data for the `uz` (Latin) locale — verified
  // in real Chrome: `new Intl.RelativeTimeFormat('uz').format(-20, 'hour')`
  // returns the untranslated "-20 h", which a doctor reading an otherwise
  // Latin-Uzbek Today row can misread as a negative duration (ROOT-TRUTH
  // review, blocking #2). uz-Cyrl, ru and en all have real ICU data, but a
  // single translated-copy table for every locale is one mechanism instead
  // of "ICU except where it silently fails," so nothing here depends on a
  // browser's relative-time coverage ever again.
  relativeTime: {
    justNow: "Just now",
    minutesAgo: counter("en", { one: "{n} minute ago", other: "{n} minutes ago" }),
    hoursAgo: counter("en", { one: "{n} hour ago", other: "{n} hours ago" }),
    daysAgo: counter("en", { one: "{n} day ago", other: "{n} days ago" }),
  },

  filterLabel: "Time period",
  filterHint: "A secondary view of resolved and past activity. It never hides today's action queue above.",
  periods: [
    { key: "today", label: "Today" },
    { key: "yesterday", label: "Yesterday" },
    { key: "weekly", label: "Weekly" },
    { key: "monthly", label: "Monthly" },
  ],
  periodUnavailable: "This period will appear once historical data for it is available.",

  needsAttention: {
    title: "Needs Attention Now",
    description: "Acute or safety-relevant items only. Normal exercise completion, normal vitals and routine adherence never appear here.",
    empty: "Nothing needs urgent attention right now.",
    emptyHint: "New critical alerts and unresolved escalations will appear here the moment they are raised.",
    time: "Time",
    action: "Action",
  },
  reviewToday: {
    title: "Review Today",
    description: "Clinically actionable but not urgent: reassessments due, trends to review, requested plan changes.",
    empty: "No reviews are due today.",
    emptyHint: "Reassessments, trends and follow-up requests will appear here as they come due.",
  },
  planReviews: {
    title: "Plans Awaiting Approval",
    description: "Every rehabilitation plan waiting on your decision, oldest first.",
    empty: "No plans are waiting for your approval.",
    emptyHint: "A newly generated or reassessed plan will appear here until you review it.",
    reason: "Reason",
    generated: "Generated",
    issues: "Issues",
    noIssues: "No safety flags raised",
    // Distinct from `noIssues` on purpose: this reads when the fortress's
    // safety_verdict was never recorded (NULL in production today), which is
    // missing data, not a clean bill of safety. PROCESS.md forbids labelling
    // missing data as benign.
    notRecordedIssue: "Safety check not recorded",
    action: "Review Plan",
    // `reason` is `plan.safety_verdict or plan.status or "pending approval"`
    // (be/app/services/doctor_today.py:_plan_review_items) — a mix of the
    // fortress's canonical verdict (OK/RESTRICT/HARD_RESTRICT,
    // app/domain/plan/lifecycle.py SafetyVerdict), the plan's own lifecycle
    // status while pending (draft/validated), and one literal fallback string.
    // Every value that reaches this row is enumerated here so the doctor never
    // sees a raw backend code.
    reasonLabels: {
      OK: "Passed automated safety check",
      RESTRICT: "Restricted by safety check",
      HARD_RESTRICT: "Hard-restricted by safety check",
      draft: "Draft",
      validated: "Validated, awaiting approval",
      draft_incomplete: "Draft needs completing",
      "pending approval": "Awaiting approval",
    } as Record<string, string>,
    // A RESTRICT/HARD_RESTRICT safety verdict is itself a safety flag,
    // independent of `severity` (plan.risk_level) — the two are different
    // backend fields and either one alone must be enough to flag the row.
    safetyFlag: {
      RESTRICT: "Safety-restricted",
      HARD_RESTRICT: "Hard safety restriction",
    } as Record<string, string>,
  },
  messages: {
    title: "Priority Messages",
    description: "Human messages only — patients, caregivers, patronage nurses, GPs and MDT colleagues. Automated notifications are never mixed in here.",
    empty: "No unread priority messages.",
    emptyHint: "New messages from patients, caregivers or your care team will appear here.",
    action: "Reply",
  },
  schedule: {
    title: "Today's Schedule",
    description: "MDT meetings and follow-up items from your notification queue. A full appointment calendar is not shown here yet.",
    empty: "Nothing scheduled from your MDT and follow-up queue.",
    emptyHint: "Meeting invitations and follow-up reminders will appear here as they are raised.",
  },
  monitoring: {
    title: "Monitoring Summary",
    description: "Clinically meaningful signals only — normal measurements stay in the longitudinal trend views, not here.",
    empty: "No clinically meaningful monitoring signals right now.",
    emptyHint: "Newly abnormal trends and unresolved monitoring events will appear here when raised.",
    unavailable: "Monitoring Summary will appear here once this signal set is available.",
  },
  assignedPatients: {
    title: "Assigned Patients",
    description: "Your active caseload, in the order the server returns it.",
    sortNote: "Sorted by most recently assigned. Clinical urgency is not used to reorder this list — see Needs Attention Now and Review Today for that.",
    columnsNote: "Rehab status, attention state, last event, next action and care-team columns will appear here once they are available.",
    condition: "Main condition",
    assignment: "Assignment",
    open: "Open",
    empty: "No patients are assigned to you yet.",
    directory: "Open patient directory",
  },
  myHub: {
    title: "MyHub Brief",
    empty: "No new MyHub items.",
    viewAll: "Open MyHub",
    itemsCount: counter("en", { one: "{n} new item", other: "{n} new items" }),
  },
};

const ru: TodayCopy = {
  loading: "Загружается клиническая очередь…",
  errorTitle: "Не удалось загрузить очередь на сегодня",
  errorDescription: "Данные ваших пациентов не изменились. Повторите попытку или откройте раздел «Пациенты», чтобы работать напрямую со списком.",
  retry: "Повторить",
  rosterErrorDescription: "Не удалось загрузить список назначенных пациентов. Повторите попытку или откройте справочник пациентов напрямую.",
  criticalBanner: counter("ru", {
    one: "{n} неподтверждённый критический пункт требует вашего внимания в первую очередь.",
    few: "{n} неподтверждённых критических пункта требуют вашего внимания в первую очередь.",
    many: "{n} неподтверждённых критических пунктов требуют вашего внимания в первую очередь.",
    other: "{n} неподтверждённых критических пункта требуют вашего внимания в первую очередь.",
  }),
  criticalBadge: counter("ru", { one: "{n} критич.", few: "{n} критич.", many: "{n} критич.", other: "{n} критич." }),
  patient: "Пациент",
  unknownPatient: (id) => `Пациент №${id}`,
  notRecorded: "Не указано",
  openChart: "Открыть карту 360°",
  reviewPlan: "Рассмотреть план",
  openInbox: "Открыть входящие",
  openMdt: "Открыть MDT",
  openNews: "Открыть MyHub",
  waiting: "Ожидает",
  escalated: "Передано вам как эскалация",
  requiredAction: { review_and_act: "Рассмотреть и принять меры", review: "Рассмотреть", read: "Ознакомиться" },
  severity: {
    critical: "Критично", high: "Высокий", normal: "Обычный", low: "Низкий",
    no_risk: "Без риска", low_risk: "Низкий риск", moderate_risk: "Умеренный риск", high_risk: "Высокий риск",
  },
  waitingUnits: { hour: "ч", day: "д" },
  relativeTime: {
    justNow: "Только что",
    minutesAgo: counter("ru", { one: "{n} минуту назад", few: "{n} минуты назад", many: "{n} минут назад", other: "{n} минуты назад" }),
    hoursAgo: counter("ru", { one: "{n} час назад", few: "{n} часа назад", many: "{n} часов назад", other: "{n} часа назад" }),
    daysAgo: counter("ru", { one: "{n} день назад", few: "{n} дня назад", many: "{n} дней назад", other: "{n} дня назад" }),
  },

  filterLabel: "Период",
  filterHint: "Дополнительный обзор завершённых и прошедших событий. Он никогда не скрывает текущую очередь действий выше.",
  periods: [
    { key: "today", label: "Сегодня" },
    { key: "yesterday", label: "Вчера" },
    { key: "weekly", label: "Неделя" },
    { key: "monthly", label: "Месяц" },
  ],
  periodUnavailable: "Этот период появится, как только для него станут доступны исторические данные.",

  needsAttention: {
    title: "Требует внимания сейчас",
    description: "Только острые и связанные с безопасностью пункты. Обычное выполнение упражнений, нормальные показатели и рутинная приверженность лечению здесь никогда не отображаются.",
    empty: "Сейчас нет пунктов, требующих срочного внимания.",
    emptyHint: "Новые критические оповещения и неразрешённые эскалации появятся здесь сразу, как только возникнут.",
    time: "Время",
    action: "Действие",
  },
  reviewToday: {
    title: "Рассмотреть сегодня",
    description: "Клинически значимо, но не срочно: назначенные переоценки, тренды для проверки, запрошенные изменения плана.",
    empty: "На сегодня нет назначенных проверок.",
    emptyHint: "Переоценки, тренды и запросы на последующее наблюдение появятся здесь по мере наступления срока.",
  },
  planReviews: {
    title: "Планы, ожидающие утверждения",
    description: "Все планы реабилитации, ожидающие вашего решения, сначала самые старые.",
    empty: "Нет планов, ожидающих вашего утверждения.",
    emptyHint: "Новый или пересмотренный план будет отображаться здесь, пока вы его не рассмотрите.",
    reason: "Причина",
    generated: "Создан",
    issues: "Проблемы",
    noIssues: "Флаги безопасности не выявлены",
    notRecordedIssue: "Проверка безопасности не зафиксирована",
    action: "Рассмотреть план",
    reasonLabels: {
      OK: "Прошёл автоматическую проверку безопасности",
      RESTRICT: "Ограничено проверкой безопасности",
      HARD_RESTRICT: "Жёстко ограничено проверкой безопасности",
      draft: "Черновик",
      validated: "Проверен, ожидает утверждения",
      draft_incomplete: "Черновик нужно дополнить",
      "pending approval": "Ожидает утверждения",
    },
    safetyFlag: {
      RESTRICT: "Ограничение безопасности",
      HARD_RESTRICT: "Жёсткое ограничение безопасности",
    },
  },
  messages: {
    title: "Приоритетные сообщения",
    description: "Только сообщения от людей — пациентов, опекунов, патронажных медсестёр, врачей общей практики и коллег по МДК. Автоматические уведомления сюда никогда не подмешиваются.",
    empty: "Нет непрочитанных приоритетных сообщений.",
    emptyHint: "Новые сообщения от пациентов, опекунов или вашей команды появятся здесь.",
    action: "Ответить",
  },
  schedule: {
    title: "Расписание на сегодня",
    description: "Встречи МДК и пункты последующего наблюдения из очереди уведомлений. Полный календарь приёмов здесь пока не отображается.",
    empty: "В очереди МДК и последующего наблюдения ничего не запланировано.",
    emptyHint: "Приглашения на встречи и напоминания о последующем наблюдении появятся здесь по мере поступления.",
  },
  monitoring: {
    title: "Сводка мониторинга",
    description: "Только клинически значимые сигналы — нормальные измерения остаются в разделах трендов, а не здесь.",
    empty: "Сейчас нет клинически значимых сигналов мониторинга.",
    emptyHint: "Новые отклонения трендов и неразрешённые события мониторинга появятся здесь по мере возникновения.",
    unavailable: "Сводка мониторинга появится здесь, как только эти данные станут доступны.",
  },
  assignedPatients: {
    title: "Назначенные пациенты",
    description: "Ваша активная нагрузка, в порядке, который возвращает сервер.",
    sortNote: "Сортировка по дате последнего назначения. Клиническая срочность не используется для изменения этого порядка — для неё см. «Требует внимания сейчас» и «Рассмотреть сегодня».",
    columnsNote: "Статус реабилитации, состояние внимания, последнее значимое событие, следующее действие и команда — появятся здесь, как только станут доступны.",
    condition: "Основной диагноз",
    assignment: "Назначение",
    open: "Открыть",
    empty: "Вам пока не назначено ни одного пациента.",
    directory: "Открыть справочник пациентов",
  },
  myHub: {
    title: "MyHub — кратко",
    empty: "Нет новых материалов MyHub.",
    viewAll: "Открыть MyHub",
    itemsCount: counter("ru", { one: "{n} новый материал", few: "{n} новых материала", many: "{n} новых материалов", other: "{n} нового материала" }),
  },
};

const uz: TodayCopy = {
  loading: "Klinik navbat yuklanmoqda…",
  errorTitle: "Bugungi navbatni yuklab bo'lmadi",
  errorDescription: "Bemorlaringiz maʼlumotlari oʻzgarmagan. Qayta urining yoki toʻgʻridan-toʻgʻri roʻyxat bilan ishlash uchun \"Bemorlar\" boʻlimini oching.",
  retry: "Qayta urinish",
  rosterErrorDescription: "Tayinlangan bemorlar roʻyxatini yuklab boʻlmadi. Qayta urining yoki bemorlar roʻyxatini toʻgʻridan-toʻgʻri oching.",
  criticalBanner: counter("uz", { one: "{n} ta tasdiqlanmagan kritik band diqqatingizni birinchi navbatda talab qiladi.", other: "{n} ta tasdiqlanmagan kritik band diqqatingizni birinchi navbatda talab qiladi." }),
  criticalBadge: counter("uz", { one: "{n} ta kritik", other: "{n} ta kritik" }),
  patient: "Bemor",
  unknownPatient: (id) => `Bemor №${id}`,
  notRecorded: "Qayd etilmagan",
  openChart: "Bemor 360 ni ochish",
  reviewPlan: "Rejani koʻrib chiqish",
  openInbox: "Xabarlarni ochish",
  openMdt: "MDT ni ochish",
  openNews: "MyHub ni ochish",
  waiting: "Kutmoqda",
  escalated: "Sizga eskalatsiya qilingan",
  requiredAction: { review_and_act: "Koʻrib chiqish va chora koʻrish", review: "Koʻrib chiqish", read: "Oʻqish" },
  severity: {
    critical: "Kritik", high: "Yuqori", normal: "Oddiy", low: "Past",
    no_risk: "Xavf yoʻq", low_risk: "Past xavf", moderate_risk: "Oʻrtacha xavf", high_risk: "Yuqori xavf",
  },
  waitingUnits: { hour: "soat", day: "kun" },
  // Uzbek Latin does not inflect a noun after a numeral: both categories of
  // each counted message keep the singular (lib/i18n/counted.ts).
  relativeTime: {
    justNow: "Hozirgina",
    minutesAgo: counter("uz", { one: "{n} daqiqa oldin", other: "{n} daqiqa oldin" }),
    hoursAgo: counter("uz", { one: "{n} soat oldin", other: "{n} soat oldin" }),
    daysAgo: counter("uz", { one: "{n} kun oldin", other: "{n} kun oldin" }),
  },

  filterLabel: "Davr",
  filterHint: "Yakunlangan va oʻtgan faoliyatning qoʻshimcha koʻrinishi. U yuqoridagi joriy vazifalar navbatini hech qachon yashirmaydi.",
  periods: [
    { key: "today", label: "Bugun" },
    { key: "yesterday", label: "Kecha" },
    { key: "weekly", label: "Haftalik" },
    { key: "monthly", label: "Oylik" },
  ],
  periodUnavailable: "Bu davr uchun tarixiy maʼlumotlar mavjud boʻlgach koʻrinadi.",

  needsAttention: {
    title: "Hozir diqqat talab qiladi",
    description: "Faqat shoshilinch va xavfsizlikka aloqador bandlar. Oddiy mashq bajarilishi, meʼyoridagi koʻrsatkichlar va odatiy rioya bu yerda hech qachon koʻrsatilmaydi.",
    empty: "Hozircha shoshilinch diqqat talab qiladigan narsa yoʻq.",
    emptyHint: "Yangi kritik ogohlantirishlar va hal etilmagan eskalatsiyalar paydo boʻlishi bilanoq shu yerda koʻrinadi.",
    time: "Vaqt",
    action: "Harakat",
  },
  reviewToday: {
    title: "Bugun koʻrib chiqish",
    description: "Klinik ahamiyatli, lekin shoshilinch emas: muddati kelgan qayta baholashlar, koʻrib chiqilishi kerak boʻlgan tendensiyalar, soʻralgan reja oʻzgarishlari.",
    empty: "Bugun uchun koʻrib chiqish muddati kelgan narsa yoʻq.",
    emptyHint: "Qayta baholashlar, tendensiyalar va kuzatuv soʻrovlari muddati kelganda shu yerda koʻrinadi.",
  },
  planReviews: {
    title: "Tasdiqlanishi kutilayotgan rejalar",
    description: "Sizning qaroringizni kutayotgan barcha reabilitatsiya rejalari, eng eskisidan boshlab.",
    empty: "Tasdiqlanishingizni kutayotgan reja yoʻq.",
    emptyHint: "Yangi yoki qayta koʻrib chiqilgan reja siz uni koʻrib chiqquningizcha shu yerda turadi.",
    reason: "Sabab",
    generated: "Yaratilgan",
    issues: "Muammolar",
    noIssues: "Xavfsizlik belgilari aniqlanmagan",
    notRecordedIssue: "Xavfsizlik tekshiruvi qayd etilmagan",
    action: "Rejani koʻrib chiqish",
    reasonLabels: {
      OK: "Xavfsizlik tekshiruvidan oʻtdi",
      RESTRICT: "Xavfsizlik tekshiruvi bilan cheklangan",
      HARD_RESTRICT: "Xavfsizlik tekshiruvi bilan qattiq cheklangan",
      draft: "Qoralama",
      validated: "Tekshirilgan, tasdiqlanishini kutmoqda",
      draft_incomplete: "Qoralamani toʻldirish kerak",
      "pending approval": "Tasdiqlash kutilmoqda",
    },
    safetyFlag: {
      RESTRICT: "Xavfsizlik cheklovi",
      HARD_RESTRICT: "Qattiq xavfsizlik cheklovi",
    },
  },
  messages: {
    title: "Muhim xabarlar",
    description: "Faqat odamlardan kelgan xabarlar — bemorlar, gʻamxoʻrlar, patronaj hamshiralari, oilaviy shifokorlar va koʻp tarmoqli jamoa aʼzolari. Avtomatik bildirishnomalar bu yerga hech qachon aralashtirilmaydi.",
    empty: "Oʻqilmagan muhim xabar yoʻq.",
    emptyHint: "Bemorlar, gʻamxoʻrlar yoki jamoangizdan yangi xabarlar shu yerda koʻrinadi.",
    action: "Javob berish",
  },
  schedule: {
    title: "Bugungi jadval",
    description: "Bildirishnomalar navbatidagi koʻp tarmoqli jamoa uchrashuvlari va kuzatuv bandlari. Toʻliq qabul kalendari hali bu yerda koʻrsatilmaydi.",
    empty: "Koʻp tarmoqli jamoa va kuzatuv navbatida hech narsa rejalashtirilmagan.",
    emptyHint: "Uchrashuv takliflari va kuzatuv eslatmalari kelib tushgach shu yerda koʻrinadi.",
  },
  monitoring: {
    title: "Monitoring xulosasi",
    description: "Faqat klinik ahamiyatli signallar — meʼyordagi oʻlchovlar bu yerda emas, uzoq muddatli tendensiya koʻrinishlarida qoladi.",
    empty: "Hozircha klinik ahamiyatli monitoring signali yoʻq.",
    emptyHint: "Yangi meʼyordan chetlanishlar va hal etilmagan monitoring hodisalari yuzaga kelganda shu yerda koʻrinadi.",
    unavailable: "Bu maʼlumotlar mavjud boʻlgach, Monitoring xulosasi shu yerda koʻrinadi.",
  },
  assignedPatients: {
    title: "Tayinlangan bemorlar",
    description: "Faol yukingiz, server qaytargan tartibda.",
    sortNote: "Eng soʻnggi tayinlanish boʻyicha saralangan. Bu tartibni oʻzgartirish uchun klinik shoshilinchlik ishlatilmaydi — buning uchun \"Hozir diqqat talab qiladi\" va \"Bugun koʻrib chiqish\" boʻlimlariga qarang.",
    columnsNote: "Reabilitatsiya holati, eʼtibor holati, soʻnggi muhim hodisa, keyingi harakat va jamoa ustunlari mavjud boʻlgach shu yerda koʻrinadi.",
    condition: "Asosiy tashxis",
    assignment: "Tayinlanish",
    open: "Ochish",
    empty: "Sizga hali bemor tayinlanmagan.",
    directory: "Bemorlar roʻyxatini ochish",
  },
  myHub: {
    title: "MyHub qisqacha",
    empty: "Yangi MyHub materiali yoʻq.",
    viewAll: "MyHub ni ochish",
    itemsCount: counter("uz", { one: "{n} ta yangi material", other: "{n} ta yangi material" }),
  },
};

const uzCyrl: TodayCopy = {
  loading: "Клиник навбат юкланмоқда…",
  errorTitle: "Бугунги навбатни юклаб бўлмади",
  errorDescription: "Беморларингиз маълумотлари ўзгармаган. Қайта уриниб кўринг ёки тўғридан-тўғри рўйхат билан ишлаш учун «Беморлар» бўлимини очинг.",
  retry: "Қайта уриниш",
  rosterErrorDescription: "Тайинланган беморлар рўйхатини юклаб бўлмади. Қайта уриниб кўринг ёки беморлар рўйхатини тўғридан-тўғри очинг.",
  criticalBanner: counter("uz-Cyrl", { one: "{n} та тасдиқланмаган критик банд эътиборингизни биринчи навбатда талаб қилади.", other: "{n} та тасдиқланмаган критик банд эътиборингизни биринчи навбатда талаб қилади." }),
  criticalBadge: counter("uz-Cyrl", { one: "{n} та критик", other: "{n} та критик" }),
  patient: "Бемор",
  unknownPatient: (id) => `Бемор №${id}`,
  notRecorded: "Қайд этилмаган",
  openChart: "Бемор 360 ни очиш",
  reviewPlan: "Режани кўриб чиқиш",
  openInbox: "Хабарларни очиш",
  openMdt: "MDT ни очиш",
  openNews: "MyHub ни очиш",
  waiting: "Кутмоқда",
  escalated: "Сизга эскалация қилинган",
  requiredAction: { review_and_act: "Кўриб чиқиш ва чора кўриш", review: "Кўриб чиқиш", read: "Ўқиш" },
  severity: {
    critical: "Критик", high: "Юқори", normal: "Одатий", low: "Паст",
    no_risk: "Хавф йўқ", low_risk: "Паст хавф", moderate_risk: "Ўртача хавф", high_risk: "Юқори хавф",
  },
  waitingUnits: { hour: "соат", day: "кун" },
  relativeTime: {
    justNow: "Ҳозиргина",
    minutesAgo: counter("uz-Cyrl", { one: "{n} дақиқа олдин", other: "{n} дақиқа олдин" }),
    hoursAgo: counter("uz-Cyrl", { one: "{n} соат олдин", other: "{n} соат олдин" }),
    daysAgo: counter("uz-Cyrl", { one: "{n} кун олдин", other: "{n} кун олдин" }),
  },

  filterLabel: "Давр",
  filterHint: "Якунланган ва ўтган фаолиятнинг қўшимча кўриниши. У юқоридаги жорий вазифалар навбатини ҳеч қачон яширмайди.",
  periods: [
    { key: "today", label: "Бугун" },
    { key: "yesterday", label: "Кеча" },
    { key: "weekly", label: "Ҳафталик" },
    { key: "monthly", label: "Ойлик" },
  ],
  periodUnavailable: "Бу давр учун тарихий маълумотлар мавжуд бўлгач кўринади.",

  needsAttention: {
    title: "Ҳозир диққат талаб қилади",
    description: "Фақат шошилинч ва хавфсизликка алоқадор бандлар. Одатий машқ бажарилиши, меъёридаги кўрсаткичлар ва одатий риоя бу ерда ҳеч қачон кўрсатилмайди.",
    empty: "Ҳозирча шошилинч диққат талаб қиладиган нарса йўқ.",
    emptyHint: "Янги критик огоҳлантиришлар ва ҳал этилмаган эскалациялар пайдо бўлиши биланоқ шу ерда кўринади.",
    time: "Вақт",
    action: "Ҳаракат",
  },
  reviewToday: {
    title: "Бугун кўриб чиқиш",
    description: "Клиник аҳамиятли, лекин шошилинч эмас: муддати келган қайта баҳолашлар, кўриб чиқилиши керак бўлган тенденциялар, сўралган режа ўзгаришлари.",
    empty: "Бугун учун кўриб чиқиш муддати келган нарса йўқ.",
    emptyHint: "Қайта баҳолашлар, тенденциялар ва кузатув сўровлари муддати келганда шу ерда кўринади.",
  },
  planReviews: {
    title: "Тасдиқланиши кутилаётган режалар",
    description: "Сизнинг қарорингизни кутаётган барча реабилитация режалари, энг эскисидан бошлаб.",
    empty: "Тасдиқлашингизни кутаётган режа йўқ.",
    emptyHint: "Янги ёки қайта кўриб чиқилган режа сиз уни кўриб чиққунингизча шу ерда туради.",
    reason: "Сабаб",
    generated: "Яратилган",
    issues: "Муаммолар",
    noIssues: "Хавфсизлик белгилари аниқланмаган",
    notRecordedIssue: "Хавфсизлик текшируви қайд этилмаган",
    action: "Режани кўриб чиқиш",
    reasonLabels: {
      OK: "Хавфсизлик текширувидан ўтди",
      RESTRICT: "Хавфсизлик текшируви билан чекланган",
      HARD_RESTRICT: "Хавфсизлик текшируви билан қаттиқ чекланган",
      draft: "Қоралама",
      validated: "Текширилган, тасдиқланишини кутмоқда",
      draft_incomplete: "Қораламани тўлдириш керак",
      "pending approval": "Тасдиқлаш кутилмоқда",
    },
    safetyFlag: {
      RESTRICT: "Хавфсизлик чеклови",
      HARD_RESTRICT: "Қаттиқ хавфсизлик чеклови",
    },
  },
  messages: {
    title: "Муҳим хабарлар",
    description: "Фақат одамлардан келган хабарлар — беморлар, ғамхўрлар, патронаж ҳамширалари, оилавий шифокорлар ва кўп тармоқли жамоа аъзолари. Автоматик билдиришномалар бу ерга ҳеч қачон аралаштирилмайди.",
    empty: "Ўқилмаган муҳим хабар йўқ.",
    emptyHint: "Беморлар, ғамхўрлар ёки жамоангиздан янги хабарлар шу ерда кўринади.",
    action: "Жавоб бериш",
  },
  schedule: {
    title: "Бугунги жадвал",
    description: "Билдиришномалар навбатидаги кўп тармоқли жамоа учрашувлари ва кузатув бандлари. Тўлиқ қабул календари ҳали бу ерда кўрсатилмайди.",
    empty: "Кўп тармоқли жамоа ва кузатув навбатида ҳеч нарса режалаштирилмаган.",
    emptyHint: "Учрашув таклифлари ва кузатув эслатмалари келиб тушгач шу ерда кўринади.",
  },
  monitoring: {
    title: "Мониторинг хулосаси",
    description: "Фақат клиник аҳамиятли сигналлар — меъёрдаги ўлчовлар бу ерда эмас, узоқ муддатли тенденция кўринишларида қолади.",
    empty: "Ҳозирча клиник аҳамиятли мониторинг сигнали йўқ.",
    emptyHint: "Янги меъёрдан четланишлар ва ҳал этилмаган мониторинг ҳодисалари юзага келганда шу ерда кўринади.",
    unavailable: "Бу маълумотлар мавжуд бўлгач, Мониторинг хулосаси шу ерда кўринади.",
  },
  assignedPatients: {
    title: "Тайинланган беморлар",
    description: "Фаол юкингиз, сервер қайтарган тартибда.",
    sortNote: "Энг сўнгги тайинланиш бўйича сараланган. Бу тартибни ўзгартириш учун клиник шошилинчлик ишлатилмайди — бунинг учун «Ҳозир диққат талаб қилади» ва «Бугун кўриб чиқиш» бўлимларига қаранг.",
    columnsNote: "Реабилитация ҳолати, эътибор ҳолати, сўнгги муҳим ҳодиса, кейинги ҳаракат ва жамоа устунлари мавжуд бўлгач шу ерда кўринади.",
    condition: "Асосий ташхис",
    assignment: "Тайинланиш",
    open: "Очиш",
    empty: "Сизга ҳали бемор тайинланмаган.",
    directory: "Беморлар рўйхатини очиш",
  },
  myHub: {
    title: "MyHub қисқача",
    empty: "Янги MyHub материали йўқ.",
    viewAll: "MyHub ни очиш",
    itemsCount: counter("uz-Cyrl", { one: "{n} та янги материал", other: "{n} та янги материал" }),
  },
};

export const todayCopy: Record<LanguageCode, TodayCopy> = { en, ru, uz, "uz-Cyrl": uzCyrl };
