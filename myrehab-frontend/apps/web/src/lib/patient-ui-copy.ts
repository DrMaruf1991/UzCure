import type { LanguageCode } from "@/lib/i18n";
import { counter, type CountFn } from "@/lib/i18n/counted";

/**
 * The words the rebuilt patient pages add (round 4): Today, Plan, Progress,
 * My disease, Teleconsult, Documents, Family, Notifications. The patient is
 * not a clinician, so these are plain words. Everything a page already said
 * keeps its corpus key (pt*, med*, sos*…) or its entry in patient-pages-copy.
 */
export type PatientUiCopy = {
  today: {
    /** The session card's title when the day has no exercise list. */
    sessionTitle: string;
    exercisesFigure: string;
    completionFigure: string;
    streakFigure: string;
    /** "{n} days in a row" — the streak on a phone, where the figure strip is not drawn. */
    streakLine: CountFn;
    progressLabel: string;
    nextExercise: string;
    howTo: string;
    details: string;
    hideDetails: string;
    viewPlan: string;
    checkinSaved: string;
    checkinFailed: string;
    checkinRecorded: string;
    painLow: string;
    painHigh: string;
    moodLow: string;
    moodHigh: string;
    measurementSaved: string;
    helpTitle: string;
    contactTitle: string;
    yourDoctor: string;
    medicationsTitle: string;
    medicationsDescription: string;
    medicationCount: CountFn;
    doseTimes: string;
    medicineColumn: string;
    howToTakeColumn: string;
    todayColumn: string;
    checkinTitle: string;
    loadingToday: string;
  };
  plan: {
    aboutTitle: string;
    phaseFigure: string;
    phaseValue: string;
    durationFigure: string;
    weeksValue: CountFn;
    exercisesFigure: string;
    finishFigure: string;
    exercisesDescription: string;
    exerciseCount: CountFn;
    openAll: string;
    closeAll: string;
    videoBadge: string;
    aboutPlanTitle: string;
    ackStep: string;
    dateStep: string;
    windowHint: string;
    acknowledgedOn: string;
    phaseCount: CountFn;
    loading: string;
  };
  progress: {
    assessmentCount: CountFn;
  };
  disease: {
    topicsFigure: string;
    importantFigure: string;
    readFigure: string;
    readValue: string;
    topicCount: CountFn;
    categoryLabel: string;
    allCategories: string;
    showLabel: string;
    all: string;
    toRead: string;
    important: string;
    source: string;
  };
  tele: {
    listTitle: string;
    count: CountFn;
    when: string;
    doctor: string;
    length: string;
    status: string;
    minutesValue: CountFn;
    noBooking: string;
  };
  docs: {
    count: CountFn;
    shown: string;
  };
  family: {
    memberCount: CountFn;
    addedOn: string;
  };
  notifications: {
    count: CountFn;
    today: string;
    yesterday: string;
    undated: string;
  };
};

export const patientUiCopy: Record<LanguageCode, PatientUiCopy> = {
  en: {
    today: {
      sessionTitle: "Today's session",
      exercisesFigure: "Exercises today",
      completionFigure: "Done today",
      streakFigure: "Full exercise days in a row",
      streakLine: counter("en", { one: "{n} full exercise day in a row", other: "{n} full exercise days in a row" }),
      progressLabel: "Today's exercises: {pct} percent done",
      nextExercise: "Next",
      howTo: "How to do it",
      details: "Show details",
      hideDetails: "Hide details",
      viewPlan: "See my whole plan",
      checkinSaved: "Today's check-in is saved.",
      checkinFailed: "We could not save your check-in. Try again.",
      checkinRecorded: "You have already checked in today.",
      painLow: "0 — no pain",
      painHigh: "10 — worst pain",
      moodLow: "1 — very low",
      moodHigh: "10 — very good",
      measurementSaved: "Measurement saved. Your doctor can see it.",
      helpTitle: "Need help now?",
      contactTitle: "Contact your care team",
      yourDoctor: "Your doctor",
      medicationsTitle: "Medications due",
      medicationsDescription: "Take each dose at its time and mark it here.",
      medicationCount: counter("en", { one: "{n} medicine", other: "{n} medicines" }),
      doseTimes: "Dose times",
      medicineColumn: "Medicine",
      howToTakeColumn: "How to take",
      todayColumn: "Today",
      checkinTitle: "How are you feeling today?",
      loadingToday: "Loading today's plan",
    },
    plan: {
      aboutTitle: "What this plan is for",
      phaseFigure: "Current stage",
      phaseValue: "{c} of {t}",
      durationFigure: "Duration",
      weeksValue: counter("en", { one: "{n} week", other: "{n} weeks" }),
      exercisesFigure: "Exercises",
      finishFigure: "Planned finish",
      exercisesDescription: "Open an exercise to see how to do it and when to stop.",
      exerciseCount: counter("en", { one: "{n} exercise", other: "{n} exercises" }),
      openAll: "Open all",
      closeAll: "Close all",
      videoBadge: "Video",
      aboutPlanTitle: "About this plan",
      ackStep: "Confirm that you have read the whole plan",
      dateStep: "Choose the day you start",
      windowHint: "Any day from {from} to {to}",
      acknowledgedOn: "Confirmed on {date}",
      phaseCount: counter("en", { one: "{n} stage", other: "{n} stages" }),
      loading: "Loading your plan",
    },
    progress: {
      assessmentCount: counter("en", { one: "{n} assessment", other: "{n} assessments" }),
    },
    disease: {
      topicsFigure: "Topics",
      importantFigure: "Important to read",
      readFigure: "Read",
      readValue: "{read} of {total}",
      topicCount: counter("en", { one: "{n} topic", other: "{n} topics" }),
      categoryLabel: "Topic",
      allCategories: "All topics",
      showLabel: "Show",
      all: "All",
      toRead: "To read",
      important: "Important",
      source: "Source",
    },
    tele: {
      listTitle: "Your appointments",
      count: counter("en", { one: "{n} appointment", other: "{n} appointments" }),
      when: "When",
      doctor: "Doctor",
      length: "Length",
      status: "Status",
      minutesValue: counter("en", { one: "{n} min", other: "{n} min" }),
      noBooking: "Your care team books appointments. Write to them to ask for one.",
    },
    docs: {
      count: counter("en", { one: "{n} document", other: "{n} documents" }),
      shown: "Showing {shown} of {total}",
    },
    family: {
      memberCount: counter("en", { one: "{n} person", other: "{n} people" }),
      addedOn: "added {date}",
    },
    notifications: {
      count: counter("en", { one: "{n} notification", other: "{n} notifications" }),
      today: "Today",
      yesterday: "Yesterday",
      undated: "No date",
    },
  },
  uz: {
    today: {
      sessionTitle: "Bugungi mashgʻulot",
      exercisesFigure: "Bugungi mashqlar",
      completionFigure: "Bugun bajarildi",
      streakFigure: "Barcha mashqlar bajarilgan kunlar ketma-ket",
      streakLine: counter("uz", { one: "{n} kun ketma-ket barcha mashqlar bajarildi", other: "{n} kun ketma-ket barcha mashqlar bajarildi" }),
      progressLabel: "Bugungi mashqlar: {pct} foiz bajarildi",
      nextExercise: "Navbatdagi",
      howTo: "Qanday bajariladi",
      details: "Batafsil",
      hideDetails: "Yopish",
      viewPlan: "Butun rejamni koʻrish",
      checkinSaved: "Bugungi holatingiz saqlandi.",
      checkinFailed: "Holatingizni saqlab boʻlmadi. Qayta urinib koʻring.",
      checkinRecorded: "Bugun holatingizni allaqachon belgilagansiz.",
      painLow: "0 — ogʻriq yoʻq",
      painHigh: "10 — eng kuchli ogʻriq",
      moodLow: "1 — juda yomon",
      moodHigh: "10 — juda yaxshi",
      measurementSaved: "Oʻlchov saqlandi. Shifokoringiz uni koʻra oladi.",
      helpTitle: "Hozir yordam kerakmi?",
      contactTitle: "Shifokor bilan aloqa",
      yourDoctor: "Shifokoringiz",
      medicationsTitle: "Bugungi dorilar",
      medicationsDescription: "Har bir dozani oʻz vaqtida iching va shu yerda belgilang.",
      medicationCount: counter("uz", { one: "{n} ta dori", other: "{n} ta dori" }),
      doseTimes: "Qabul vaqtlari",
      medicineColumn: "Dori",
      howToTakeColumn: "Qanday ichiladi",
      todayColumn: "Bugun",
      checkinTitle: "Bugun oʻzingizni qanday his qilyapsiz?",
      loadingToday: "Bugungi reja yuklanmoqda",
    },
    plan: {
      aboutTitle: "Bu reja nima uchun",
      phaseFigure: "Joriy bosqich",
      phaseValue: "{c} / {t}",
      durationFigure: "Davomiyligi",
      weeksValue: counter("uz", { one: "{n} hafta", other: "{n} hafta" }),
      exercisesFigure: "Mashqlar",
      finishFigure: "Tugash sanasi",
      exercisesDescription: "Qanday bajarish va qachon toʻxtashni koʻrish uchun mashqni oching.",
      exerciseCount: counter("uz", { one: "{n} ta mashq", other: "{n} ta mashq" }),
      openAll: "Hammasini ochish",
      closeAll: "Hammasini yopish",
      videoBadge: "Video",
      aboutPlanTitle: "Reja haqida",
      ackStep: "Rejani toʻliq oʻqiganingizni tasdiqlang",
      dateStep: "Boshlash kunini tanlang",
      windowHint: "{from} dan {to} gacha istalgan kun",
      acknowledgedOn: "{date} kuni tasdiqlandi",
      phaseCount: counter("uz", { one: "{n} ta bosqich", other: "{n} ta bosqich" }),
      loading: "Rejangiz yuklanmoqda",
    },
    progress: {
      assessmentCount: counter("uz", { one: "{n} ta baholash", other: "{n} ta baholash" }),
    },
    disease: {
      topicsFigure: "Mavzular",
      importantFigure: "Oʻqish muhim",
      readFigure: "Oʻqilgan",
      readValue: "{read} / {total}",
      topicCount: counter("uz", { one: "{n} ta mavzu", other: "{n} ta mavzu" }),
      categoryLabel: "Mavzu",
      allCategories: "Barcha mavzular",
      showLabel: "Koʻrsatish",
      all: "Barchasi",
      toRead: "Oʻqilmagan",
      important: "Muhim",
      source: "Manba",
    },
    tele: {
      listTitle: "Uchrashuvlaringiz",
      count: counter("uz", { one: "{n} ta uchrashuv", other: "{n} ta uchrashuv" }),
      when: "Qachon",
      doctor: "Shifokor",
      length: "Davomiyligi",
      status: "Holati",
      minutesValue: counter("uz", { one: "{n} daqiqa", other: "{n} daqiqa" }),
      noBooking: "Uchrashuvni parvarish jamoangiz belgilaydi. Soʻrash uchun ularga yozing.",
    },
    docs: {
      count: counter("uz", { one: "{n} ta hujjat", other: "{n} ta hujjat" }),
      shown: "{total} tadan {shown} tasi koʻrsatilgan",
    },
    family: {
      memberCount: counter("uz", { one: "{n} kishi", other: "{n} kishi" }),
      addedOn: "{date} kuni qoʻshilgan",
    },
    notifications: {
      count: counter("uz", { one: "{n} ta bildirishnoma", other: "{n} ta bildirishnoma" }),
      today: "Bugun",
      yesterday: "Kecha",
      undated: "Sanasiz",
    },
  },
  ru: {
    today: {
      sessionTitle: "Занятие на сегодня",
      exercisesFigure: "Упражнения сегодня",
      completionFigure: "Сделано сегодня",
      streakFigure: "Дни подряд со всеми упражнениями",
      streakLine: counter("ru", { one: "{n} день подряд со всеми упражнениями", few: "{n} дня подряд со всеми упражнениями", many: "{n} дней подряд со всеми упражнениями", other: "{n} дня подряд со всеми упражнениями" }),
      progressLabel: "Упражнения на сегодня: выполнено {pct} процентов",
      nextExercise: "Следующее",
      howTo: "Как выполнять",
      details: "Подробнее",
      hideDetails: "Скрыть",
      viewPlan: "Открыть весь план",
      checkinSaved: "Ваше самочувствие на сегодня сохранено.",
      checkinFailed: "Не удалось сохранить самочувствие. Попробуйте ещё раз.",
      checkinRecorded: "Сегодня вы уже отметили самочувствие.",
      painLow: "0 — боли нет",
      painHigh: "10 — сильнейшая боль",
      moodLow: "1 — очень плохое",
      moodHigh: "10 — очень хорошее",
      measurementSaved: "Измерение сохранено. Ваш врач его увидит.",
      helpTitle: "Нужна помощь сейчас?",
      contactTitle: "Связь с врачом",
      yourDoctor: "Ваш врач",
      medicationsTitle: "Лекарства на сегодня",
      medicationsDescription: "Принимайте каждую дозу вовремя и отмечайте её здесь.",
      medicationCount: counter("ru", { one: "Лекарств: {n}", few: "Лекарств: {n}", many: "Лекарств: {n}", other: "Лекарств: {n}" }),
      doseTimes: "Время приёма",
      medicineColumn: "Лекарство",
      howToTakeColumn: "Как принимать",
      todayColumn: "Сегодня",
      checkinTitle: "Как вы себя чувствуете сегодня?",
      loadingToday: "Загружаем план на сегодня",
    },
    plan: {
      aboutTitle: "Для чего этот план",
      phaseFigure: "Текущий этап",
      phaseValue: "{c} из {t}",
      durationFigure: "Длительность",
      weeksValue: counter("ru", { one: "{n} нед.", few: "{n} нед.", many: "{n} нед.", other: "{n} нед." }),
      exercisesFigure: "Упражнения",
      finishFigure: "Окончание",
      exercisesDescription: "Откройте упражнение, чтобы увидеть, как его выполнять и когда остановиться.",
      exerciseCount: counter("ru", { one: "Упражнений: {n}", few: "Упражнений: {n}", many: "Упражнений: {n}", other: "Упражнений: {n}" }),
      openAll: "Раскрыть все",
      closeAll: "Свернуть все",
      videoBadge: "Видео",
      aboutPlanTitle: "О плане",
      ackStep: "Подтвердите, что прочитали весь план",
      dateStep: "Выберите день начала",
      windowHint: "Любой день с {from} по {to}",
      acknowledgedOn: "Подтверждено {date}",
      phaseCount: counter("ru", { one: "Этапов: {n}", few: "Этапов: {n}", many: "Этапов: {n}", other: "Этапов: {n}" }),
      loading: "Загружаем ваш план",
    },
    progress: {
      assessmentCount: counter("ru", { one: "Оценок: {n}", few: "Оценок: {n}", many: "Оценок: {n}", other: "Оценок: {n}" }),
    },
    disease: {
      topicsFigure: "Темы",
      importantFigure: "Важно прочитать",
      readFigure: "Прочитано",
      readValue: "{read} из {total}",
      topicCount: counter("ru", { one: "Тем: {n}", few: "Тем: {n}", many: "Тем: {n}", other: "Тем: {n}" }),
      categoryLabel: "Тема",
      allCategories: "Все темы",
      showLabel: "Показать",
      all: "Все",
      toRead: "Не прочитано",
      important: "Важное",
      source: "Источник",
    },
    tele: {
      listTitle: "Ваши приёмы",
      count: counter("ru", { one: "Приёмов: {n}", few: "Приёмов: {n}", many: "Приёмов: {n}", other: "Приёмов: {n}" }),
      when: "Когда",
      doctor: "Врач",
      length: "Длительность",
      status: "Статус",
      minutesValue: counter("ru", { one: "{n} мин", few: "{n} мин", many: "{n} мин", other: "{n} мин" }),
      noBooking: "Приём назначает ваша команда лечения. Напишите ей, чтобы попросить о приёме.",
    },
    docs: {
      count: counter("ru", { one: "Документов: {n}", few: "Документов: {n}", many: "Документов: {n}", other: "Документов: {n}" }),
      shown: "Показано {shown} из {total}",
    },
    family: {
      memberCount: counter("ru", { one: "Человек: {n}", few: "Человек: {n}", many: "Человек: {n}", other: "Человек: {n}" }),
      addedOn: "добавлен(а) {date}",
    },
    notifications: {
      count: counter("ru", { one: "Уведомлений: {n}", few: "Уведомлений: {n}", many: "Уведомлений: {n}", other: "Уведомлений: {n}" }),
      today: "Сегодня",
      yesterday: "Вчера",
      undated: "Без даты",
    },
  },
  "uz-Cyrl": {
    today: {
      sessionTitle: "Бугунги машғулот",
      exercisesFigure: "Бугунги машқлар",
      completionFigure: "Бугун бажарилди",
      streakFigure: "Барча машқлар бажарилган кунлар кетма-кет",
      streakLine: counter("uz-Cyrl", { one: "{n} кун кетма-кет барча машқлар бажарилди", other: "{n} кун кетма-кет барча машқлар бажарилди" }),
      progressLabel: "Бугунги машқлар: {pct} фоиз бажарилди",
      nextExercise: "Навбатдаги",
      howTo: "Қандай бажарилади",
      details: "Батафсил",
      hideDetails: "Ёпиш",
      viewPlan: "Бутун режамни кўриш",
      checkinSaved: "Бугунги ҳолатингиз сақланди.",
      checkinFailed: "Ҳолатингизни сақлаб бўлмади. Қайта уриниб кўринг.",
      checkinRecorded: "Бугун ҳолатингизни аллақачон белгилагансиз.",
      painLow: "0 — оғриқ йўқ",
      painHigh: "10 — энг кучли оғриқ",
      moodLow: "1 — жуда ёмон",
      moodHigh: "10 — жуда яхши",
      measurementSaved: "Ўлчов сақланди. Шифокорингиз уни кўра олади.",
      helpTitle: "Ҳозир ёрдам керакми?",
      contactTitle: "Шифокор билан алоқа",
      yourDoctor: "Шифокорингиз",
      medicationsTitle: "Бугунги дорилар",
      medicationsDescription: "Ҳар бир дозани ўз вақтида ичинг ва шу ерда белгиланг.",
      medicationCount: counter("uz-Cyrl", { one: "{n} та дори", other: "{n} та дори" }),
      doseTimes: "Қабул вақтлари",
      medicineColumn: "Дори",
      howToTakeColumn: "Қандай ичилади",
      todayColumn: "Бугун",
      checkinTitle: "Бугун ўзингизни қандай ҳис қиляпсиз?",
      loadingToday: "Бугунги режа юкланмоқда",
    },
    plan: {
      aboutTitle: "Бу режа нима учун",
      phaseFigure: "Жорий босқич",
      phaseValue: "{c} / {t}",
      durationFigure: "Давомийлиги",
      weeksValue: counter("uz-Cyrl", { one: "{n} ҳафта", other: "{n} ҳафта" }),
      exercisesFigure: "Машқлар",
      finishFigure: "Тугаш санаси",
      exercisesDescription: "Қандай бажариш ва қачон тўхташни кўриш учун машқни очинг.",
      exerciseCount: counter("uz-Cyrl", { one: "{n} та машқ", other: "{n} та машқ" }),
      openAll: "Ҳаммасини очиш",
      closeAll: "Ҳаммасини ёпиш",
      videoBadge: "Видео",
      aboutPlanTitle: "Режа ҳақида",
      ackStep: "Режани тўлиқ ўқиганингизни тасдиқланг",
      dateStep: "Бошлаш кунини танланг",
      windowHint: "{from} дан {to} гача исталган кун",
      acknowledgedOn: "{date} куни тасдиқланди",
      phaseCount: counter("uz-Cyrl", { one: "{n} та босқич", other: "{n} та босқич" }),
      loading: "Режангиз юкланмоқда",
    },
    progress: {
      assessmentCount: counter("uz-Cyrl", { one: "{n} та баҳолаш", other: "{n} та баҳолаш" }),
    },
    disease: {
      topicsFigure: "Мавзулар",
      importantFigure: "Ўқиш муҳим",
      readFigure: "Ўқилган",
      readValue: "{read} / {total}",
      topicCount: counter("uz-Cyrl", { one: "{n} та мавзу", other: "{n} та мавзу" }),
      categoryLabel: "Мавзу",
      allCategories: "Барча мавзулар",
      showLabel: "Кўрсатиш",
      all: "Барчаси",
      toRead: "Ўқилмаган",
      important: "Муҳим",
      source: "Манба",
    },
    tele: {
      listTitle: "Учрашувларингиз",
      count: counter("uz-Cyrl", { one: "{n} та учрашув", other: "{n} та учрашув" }),
      when: "Қачон",
      doctor: "Шифокор",
      length: "Давомийлиги",
      status: "Ҳолати",
      minutesValue: counter("uz-Cyrl", { one: "{n} дақиқа", other: "{n} дақиқа" }),
      noBooking: "Учрашувни парвариш жамоангиз белгилайди. Сўраш учун уларга ёзинг.",
    },
    docs: {
      count: counter("uz-Cyrl", { one: "{n} та ҳужжат", other: "{n} та ҳужжат" }),
      shown: "{total} тадан {shown} таси кўрсатилган",
    },
    family: {
      memberCount: counter("uz-Cyrl", { one: "{n} киши", other: "{n} киши" }),
      addedOn: "{date} куни қўшилган",
    },
    notifications: {
      count: counter("uz-Cyrl", { one: "{n} та билдиришнома", other: "{n} та билдиришнома" }),
      today: "Бугун",
      yesterday: "Кеча",
      undated: "Санасиз",
    },
  },
};
