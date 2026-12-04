import type { LanguageCode } from "@/lib/i18n";

export type LocalizedText = Record<LanguageCode, string>;

export const doctorTodayTitle: LocalizedText = {
  en: "Clinical command center",
  uz: "Klinik boshqaruv markazi",
  ru: "Центр управления лечением",
  "uz-Cyrl": "Клиник бошқарув маркази",
};

export const doctorTodayEyebrow: LocalizedText = {
  en: "Today's queue",
  uz: "Bugungi navbat",
  ru: "Очередь на сегодня",
  "uz-Cyrl": "Бугунги навбат",
};

export const patientTodayTitle: LocalizedText = {
  en: "Today's recovery plan",
  uz: "Bugungi tiklanish rejasi",
  ru: "План восстановления на сегодня",
  "uz-Cyrl": "Бугунги тикланиш режаси",
};

export const patientTodayEyebrow: LocalizedText = {
  en: "My recovery",
  uz: "Mening tiklanishim",
  ru: "Моё восстановление",
  "uz-Cyrl": "Менинг тикланишим",
};

export const doctorTodayCopy = {
  en: {
    summary: "Queue summary", assigned: "Assigned patients", review: "Needs review", highRisk: "High risk", alerts: "Open clinical work",
    periods: ["Today", "Yesterday", "Weekly", "Monthly"], periodLabel: "Queue period", unavailablePeriod: "This view will appear when the care team publishes period data.",
    signals: "Clinical signals", availability: "Counts appear when recorded", noCount: "No count recorded",
    groups: [
      { name: "Safety", hint: "Review urgent concerns first." },
      { name: "Awaiting you", hint: "Decisions that require a doctor." },
      { name: "Progression", hint: "Upcoming plan decisions." },
    ],
    items: [
      ["High-risk alerts", "Critical or high-priority alerts for your assigned patients."], ["Deterioration watch", "Patients whose adherence or condition may be worsening."], ["Abnormal monitoring", "Measurements outside the agreed clinical range."],
      ["Missed rehabilitation", "Recent adherence concerns that need review."], ["Plans awaiting approval", "New or revised plans waiting for physician review."], ["Unread clinical messages", "Unread messages that may change today's priority."],
      ["Scheduled reviews", "Planned reassessments and follow-up checks."], ["MDT actions", "Multidisciplinary decisions awaiting sign-off."], ["Plan progression", "Plans ready for progression, pause, or reassessment."],
    ],
    safeCounts: "A dash means no count was recorded; it does not mean zero.", priority: "Assigned patients", priorityDescriptionBase: "Newest assignment first; clinical urgency is not ranked here yet.",
    directory: "Open patient directory", empty: "No patients are assigned to you yet.", patient: "Patient", diagnosis: "Diagnosis", assignment: "Assignment", actions: "Actions", notRecorded: "Not recorded", openChart: "Open chart", caption: "Patients assigned to you", medicationQueue: "Medication adherence", medicationQueueDescription: "Skipped or missed prescribed doses from your assigned patients in the last 14 days.", medicationQueueEmpty: "No skipped or missed prescribed doses were recorded in the last 14 days.", medication: "Medication", doseSlot: "Dose slot", skipped: "Skipped", missed: "Missed",
  },
  uz: {
    summary: "Navbat xulosasi", assigned: "Tayinlangan bemorlar", review: "Koʻrib chiqish kerak", highRisk: "Yuqori xavf", alerts: "Ochiq klinik vazifalar",
    periods: ["Bugun", "Kecha", "Haftalik", "Oylik"], periodLabel: "Navbat davri", unavailablePeriod: "Davolash jamoasi davr maʼlumotlarini joylagach, bu koʻrinish ochiladi.",
    signals: "Klinik signallar", availability: "Qayd etilgan sonlar koʻrsatiladi", noCount: "Son qayd etilmagan",
    groups: [
      { name: "Xavfsizlik", hint: "Avval shoshilinch holatlarni koʻrib chiqing." },
      { name: "Sizning qaroringiz", hint: "Shifokor qarorini kutayotgan ishlar." },
      { name: "Keyingi bosqich", hint: "Rejadagi navbatdagi qarorlar." },
    ],
    items: [
      ["Yuqori xavfli ogohlantirishlar", "Tayinlangan bemorlar boʻyicha jiddiy yoki yuqori ustuvor ogohlantirishlar."], ["Yomonlashuv nazorati", "Davolanishga rioya qilishi yoki holati yomonlashishi mumkin boʻlgan bemorlar."], ["Meʼyordan tashqari koʻrsatkichlar", "Kelishilgan klinik oraliqdan tashqaridagi oʻlchovlar."],
      ["Oʻtkazib yuborilgan reabilitatsiya", "Koʻrib chiqilishi kerak boʻlgan soʻnggi rioya muammolari."], ["Tasdiqlanishi kutilayotgan rejalar", "Shifokor koʻrib chiqishini kutayotgan yangi yoki yangilangan rejalar."], ["Oʻqilmagan klinik xabarlar", "Bugungi ustuvorlikni oʻzgartirishi mumkin boʻlgan xabarlar."],
      ["Rejalashtirilgan koʻriklar", "Rejali qayta baholash va kuzatuv tekshiruvlari."], ["Koʻp tarmoqli jamoa vazifalari", "Tasdiqni kutayotgan jamoaviy klinik qarorlar."], ["Rejaning keyingi bosqichi", "Davom ettirish, toʻxtatib turish yoki qayta baholashga tayyor rejalar."],
    ],
    safeCounts: "Chiziqcha son qayd etilmaganini bildiradi; bu nol degani emas.", priority: "Tayinlangan bemorlar", priorityDescriptionBase: "Avval eng yangi tayinlov; klinik shoshilinchlik bu yerda hali tartiblanmagan.",
    directory: "Bemorlar roʻyxatini ochish", empty: "Sizga hali bemor tayinlanmagan.", patient: "Bemor", diagnosis: "Tashxis", assignment: "Tayinlov", actions: "Amallar", notRecorded: "Qayd etilmagan", openChart: "Kartani ochish", caption: "Sizga tayinlangan bemorlar", medicationQueue: "Dori qabuliga rioya", medicationQueueDescription: "Oxirgi 14 kunda tayinlangan bemorlaringiz oʻtkazib yuborgan yoki qabul qilmagan buyurilgan dozalar.", medicationQueueEmpty: "Oxirgi 14 kunda oʻtkazib yuborilgan yoki qabul qilinmagan buyurilgan dozalar qayd etilmadi.", medication: "Dori", doseSlot: "Qabul vaqti", skipped: "Oʻtkazib yuborildi", missed: "Qabul qilinmadi",
  },
  ru: {
    summary: "Сводка очереди", assigned: "Назначенные пациенты", review: "Требуют рассмотрения", highRisk: "Высокий риск", alerts: "Открытые клинические задачи",
    periods: ["Сегодня", "Вчера", "Неделя", "Месяц"], periodLabel: "Период очереди", unavailablePeriod: "Этот раздел появится после публикации данных командой лечения.",
    signals: "Клинические сигналы", availability: "Количество показывается после регистрации", noCount: "Количество не зарегистрировано",
    groups: [
      { name: "Безопасность", hint: "Сначала рассмотрите срочные вопросы." },
      { name: "Ожидают вас", hint: "Решения, требующие участия врача." },
      { name: "Прогрессирование", hint: "Предстоящие решения по плану." },
    ],
    items: [
      ["Оповещения высокого риска", "Критические или приоритетные оповещения по назначенным пациентам."], ["Контроль ухудшения", "Пациенты, у которых может ухудшаться состояние или соблюдение плана."], ["Отклонения мониторинга", "Измерения вне согласованного клинического диапазона."],
      ["Пропущенная реабилитация", "Недавние проблемы соблюдения плана, требующие рассмотрения."], ["Планы на утверждение", "Новые или изменённые планы, ожидающие рассмотрения врачом."], ["Непрочитанные клинические сообщения", "Непрочитанные сообщения, которые могут изменить сегодняшний приоритет."],
      ["Плановые осмотры", "Запланированные повторные оценки и контрольные проверки."], ["Действия МДК", "Мультидисциплинарные решения, ожидающие утверждения."], ["Изменение этапа плана", "Планы, готовые к прогрессированию, приостановке или повторной оценке."],
    ],
    safeCounts: "Тире означает, что количество не зарегистрировано; это не означает ноль.", priority: "Назначенные пациенты", priorityDescriptionBase: "Сначала последние назначения; по клинической срочности здесь пока не ранжируется.",
    directory: "Открыть список пациентов", empty: "Вам пока не назначены пациенты.", patient: "Пациент", diagnosis: "Диагноз", assignment: "Назначение", actions: "Действия", notRecorded: "Не зарегистрировано", openChart: "Открыть карту", caption: "Назначенные вам пациенты", medicationQueue: "Соблюдение приёма лекарств", medicationQueueDescription: "Пропущенные или не принятые назначенные дозы ваших пациентов за последние 14 дней.", medicationQueueEmpty: "За последние 14 дней пропущенные или не принятые назначенные дозы не зарегистрированы.", medication: "Лекарство", doseSlot: "Время дозы", skipped: "Пропущено", missed: "Не принято",
  },
  "uz-Cyrl": {
    summary: "Навбат хулосаси", assigned: "Тайинланган беморлар", review: "Кўриб чиқиш керак", highRisk: "Юқори хавф", alerts: "Очиқ клиник вазифалар",
    periods: ["Бугун", "Кеча", "Ҳафталик", "Ойлик"], periodLabel: "Навбат даври", unavailablePeriod: "Даволаш жамоаси давр маълумотларини жойлагач, бу кўриниш очилади.",
    signals: "Клиник сигналлар", availability: "Қайд этилган сонлар кўрсатилади", noCount: "Сон қайд этилмаган",
    groups: [
      { name: "Хавфсизлик", hint: "Аввал шошилинч ҳолатларни кўриб чиқинг." },
      { name: "Сизнинг қарорингиз", hint: "Шифокор қарорини кутаётган ишлар." },
      { name: "Кейинги босқич", hint: "Режадаги навбатдаги қарорлар." },
    ],
    items: [
      ["Юқори хавфли огоҳлантиришлар", "Тайинланган беморлар бўйича жиддий ёки юқори устувор огоҳлантиришлар."], ["Ёмонлашув назорати", "Даволанишга риоя қилиши ёки ҳолати ёмонлашиши мумкин бўлган беморлар."], ["Меъёрдан ташқари кўрсаткичлар", "Келишилган клиник оралиқдан ташқаридаги ўлчовлар."],
      ["Ўтказиб юборилган реабилитация", "Кўриб чиқилиши керак бўлган сўнгги риоя муаммолари."], ["Тасдиқланиши кутилаётган режалар", "Шифокор кўриб чиқишини кутаётган янги ёки янгиланган режалар."], ["Ўқилмаган клиник хабарлар", "Бугунги устуворликни ўзгартириши мумкин бўлган хабарлар."],
      ["Режалаштирилган кўриклар", "Режали қайта баҳолаш ва кузатув текширувлари."], ["Кўп тармоқли жамоа вазифалари", "Тасдиқни кутаётган жамоавий клиник қарорлар."], ["Режанинг кейинги босқичи", "Давом эттириш, тўхтатиб туриш ёки қайта баҳолашга тайёр режалар."],
    ],
    safeCounts: "Чизиқча сон қайд этилмаганини билдиради; бу нол дегани эмас.", priority: "Тайинланган беморлар", priorityDescriptionBase: "Аввал энг янги тайинлов; клиник шошилинчлик бу ерда ҳали тартибланмаган.",
    directory: "Беморлар рўйхатини очиш", empty: "Сизга ҳали бемор тайинланмаган.", patient: "Бемор", diagnosis: "Ташхис", assignment: "Тайинлов", actions: "Амаллар", notRecorded: "Қайд этилмаган", openChart: "Картани очиш", caption: "Сизга тайинланган беморлар", medicationQueue: "Дори қабулига риоя", medicationQueueDescription: "Охирги 14 кунда тайинланган беморларингиз ўтказиб юборган ёки қабул қилмаган буюрилган дозалар.", medicationQueueEmpty: "Охирги 14 кунда ўтказиб юборилган ёки қабул қилинмаган буюрилган дозалар қайд этилмади.", medication: "Дори", doseSlot: "Қабул вақти", skipped: "Ўтказиб юборилди", missed: "Қабул қилинмади",
  },
} as const;

/**
 * Doctor PATIENTS directory (DD-§7), rebuilt over GET /doctor/patients (the
 * registry endpoint: app/api/endpoints/doctor/patients.py). Kept separate
 * from `doctorTodayCopy` — a different screen, a different column set — so a
 * label change here can never silently reword the Today queue.
 *
 * DD-§7's recommended table also lists Age/Sex, Attention, GP, Patronage
 * Nurse and Next action columns. The registry response carries none of
 * those fields (verified against DoctorPatientsRegistryItemResponse,
 * 2026-09-14), so this copy has no strings for them — inventing a label for
 * a column with nothing to put under it would be the same defect as
 * inventing the data itself.
 */
export const doctorPatientsCopy: Record<
  LanguageCode,
  {
    searchPlaceholder: string;
    searchAria: string;
    statusFilterLabel: string;
    statusFilterAll: string;
    colProgress: string;
    colLastActivity: string;
    colRole: string;
    colAssigned: string;
    activeToday: string;
    metricMatching: string;
    metricTaskCompletion: string;
    actionOpen360: string;
    actionMessage: string;
    actionReviewPlan: string;
    actionStartGeneration: string;
    actionReviewMonitoring: string;
    noResults: string;
    paginationPrev: string;
    paginationNext: string;
    paginationLabel: string;
    pageOf: (page: number, total: number) => string;
  }
> = {
  en: {
    searchPlaceholder: "Search by name, ID or diagnosis",
    searchAria: "Search assigned patients by name, ID or diagnosis",
    statusFilterLabel: "Rehab status",
    statusFilterAll: "All statuses",
    colProgress: "Progress",
    colLastActivity: "Last activity",
    colRole: "Role",
    colAssigned: "Assigned since",
    activeToday: "Active today",
    metricMatching: "Matching patients",
    metricTaskCompletion: "14-day task completion",
    actionOpen360: "Open Patient 360",
    actionMessage: "Message",
    actionReviewPlan: "Review active plan",
    actionStartGeneration: "Start new rehab generation",
    actionReviewMonitoring: "Review monitoring",
    noResults: "No patients match this search.",
    paginationPrev: "Previous",
    paginationNext: "Next",
    paginationLabel: "Pagination",
    pageOf: (page, total) => `Page ${page} of ${total}`,
  },
  uz: {
    searchPlaceholder: "Ism, ID yoki tashxis boʻyicha qidiring",
    searchAria: "Tayinlangan bemorlarni ism, ID yoki tashxis boʻyicha qidirish",
    statusFilterLabel: "Reabilitatsiya holati",
    statusFilterAll: "Barcha holatlar",
    colProgress: "Bajarilishi",
    colLastActivity: "Oxirgi faollik",
    colRole: "Rol",
    colAssigned: "Biriktirilgan sana",
    activeToday: "Bugun faol",
    metricMatching: "Mos bemorlar",
    metricTaskCompletion: "14 kunlik topshiriq bajarilishi",
    actionOpen360: "Bemor 360 ni ochish",
    actionMessage: "Xabar",
    actionReviewPlan: "Faol rejani koʻrib chiqish",
    actionStartGeneration: "Yangi reabilitatsiya yaratish",
    actionReviewMonitoring: "Kuzatuvni koʻrib chiqish",
    noResults: "Bu qidiruvga mos bemor topilmadi.",
    paginationPrev: "Oldingi",
    paginationNext: "Keyingi",
    paginationLabel: "Sahifalash",
    pageOf: (page, total) => `${page}-sahifa, jami ${total}`,
  },
  ru: {
    searchPlaceholder: "Поиск по имени, ID или диагнозу",
    searchAria: "Поиск закреплённых пациентов по имени, ID или диагнозу",
    statusFilterLabel: "Статус реабилитации",
    statusFilterAll: "Все статусы",
    colProgress: "Прогресс",
    colLastActivity: "Последняя активность",
    colRole: "Роль",
    colAssigned: "Назначен с",
    activeToday: "Активны сегодня",
    metricMatching: "Подходящие пациенты",
    metricTaskCompletion: "Выполнение заданий за 14 дней",
    actionOpen360: "Открыть карту 360",
    actionMessage: "Сообщение",
    actionReviewPlan: "Просмотреть активный план",
    actionStartGeneration: "Начать новую реабилитацию",
    actionReviewMonitoring: "Просмотреть наблюдение",
    noResults: "Нет пациентов по этому запросу.",
    paginationPrev: "Назад",
    paginationNext: "Далее",
    paginationLabel: "Пагинация",
    pageOf: (page, total) => `Страница ${page} из ${total}`,
  },
  "uz-Cyrl": {
    searchPlaceholder: "Исм, ID ёки ташхис бўйича қидиринг",
    searchAria: "Тайинланган беморларни исм, ID ёки ташхис бўйича қидириш",
    statusFilterLabel: "Реабилитация ҳолати",
    statusFilterAll: "Барча ҳолатлар",
    colProgress: "Бажарилиши",
    colLastActivity: "Охирги фаоллик",
    colRole: "Рол",
    colAssigned: "Бириктирилган сана",
    activeToday: "Бугун фаол",
    metricMatching: "Мос беморлар",
    metricTaskCompletion: "14 кунлик топшириқ бажарилиши",
    actionOpen360: "Бемор 360 ни очиш",
    actionMessage: "Хабар",
    actionReviewPlan: "Фаол режани кўриб чиқиш",
    actionStartGeneration: "Янги реабилитация яратиш",
    actionReviewMonitoring: "Кузатувни кўриб чиқиш",
    noResults: "Бу қидирувга мос бемор топилмади.",
    paginationPrev: "Олдинги",
    paginationNext: "Кейинги",
    paginationLabel: "Саҳифалаш",
    pageOf: (page, total) => `${page}-саҳифа, жами ${total}`,
  },
};
