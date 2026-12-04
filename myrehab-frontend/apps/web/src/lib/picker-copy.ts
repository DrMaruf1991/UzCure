import type { LanguageCode } from "@/lib/i18n";

/**
 * The words of the kit's date and time pickers (components/uz/ui/calendar.tsx,
 * date-picker.tsx): the typed-field placeholders, the popup's buttons and the
 * messages a field reports when what was typed is not a date it can take.
 * Keyed by LanguageCode, so a missing translation is a type error.
 */
export type PickerCopy = {
  /** What a date field shows while empty; also the format it reads. */
  datePlaceholder: string;
  timePlaceholder: string;
  calendar: string;
  chooseDate: string;
  chooseTime: string;
  chooseDateTime: string;
  chooseMonth: string;
  chooseYear: string;
  previousMonth: string;
  nextMonth: string;
  previousYear: string;
  nextYear: string;
  previousYears: string;
  nextYears: string;
  today: string;
  now: string;
  clear: string;
  done: string;
  hours: string;
  minutes: string;
  time: string;
  invalidDate: string;
  invalidTime: string;
  invalidDateTime: string;
  /** {date} is the earliest date the field takes. */
  beforeMin: string;
  /** {date} is the latest date the field takes. */
  afterMax: string;
  unavailable: string;
};

export const pickerCopy: Record<LanguageCode, PickerCopy> = {
  en: {
    datePlaceholder: "DD.MM.YYYY",
    timePlaceholder: "HH:MM",
    calendar: "Calendar",
    chooseDate: "Choose date",
    chooseTime: "Choose time",
    chooseDateTime: "Choose date and time",
    chooseMonth: "Choose month",
    chooseYear: "Choose year",
    previousMonth: "Previous month",
    nextMonth: "Next month",
    previousYear: "Previous year",
    nextYear: "Next year",
    previousYears: "Earlier years",
    nextYears: "Later years",
    today: "Today",
    now: "Now",
    clear: "Clear",
    done: "Done",
    hours: "Hours",
    minutes: "Minutes",
    time: "Time",
    invalidDate: "Enter a date as DD.MM.YYYY.",
    invalidTime: "Enter a time as HH:MM.",
    invalidDateTime: "Enter a date and time as DD.MM.YYYY HH:MM.",
    beforeMin: "Choose {date} or later.",
    afterMax: "Choose {date} or earlier.",
    unavailable: "This date cannot be chosen.",
  },
  uz: {
    datePlaceholder: "KK.OO.YYYY",
    timePlaceholder: "SS:DD",
    calendar: "Taqvim",
    chooseDate: "Sanani tanlash",
    chooseTime: "Vaqtni tanlash",
    chooseDateTime: "Sana va vaqtni tanlash",
    chooseMonth: "Oyni tanlash",
    chooseYear: "Yilni tanlash",
    previousMonth: "Oldingi oy",
    nextMonth: "Keyingi oy",
    previousYear: "Oldingi yil",
    nextYear: "Keyingi yil",
    previousYears: "Oldingi yillar",
    nextYears: "Keyingi yillar",
    today: "Bugun",
    now: "Hozir",
    clear: "Tozalash",
    done: "Tayyor",
    hours: "Soat",
    minutes: "Daqiqa",
    time: "Vaqt",
    invalidDate: "Sanani KK.OO.YYYY koʻrinishida kiriting.",
    invalidTime: "Vaqtni SS:DD koʻrinishida kiriting.",
    invalidDateTime: "Sana va vaqtni KK.OO.YYYY SS:DD koʻrinishida kiriting.",
    beforeMin: "{date} yoki undan keyingi sanani tanlang.",
    afterMax: "{date} yoki undan oldingi sanani tanlang.",
    unavailable: "Bu sanani tanlab boʻlmaydi.",
  },
  ru: {
    datePlaceholder: "ДД.ММ.ГГГГ",
    timePlaceholder: "ЧЧ:ММ",
    calendar: "Календарь",
    chooseDate: "Выбрать дату",
    chooseTime: "Выбрать время",
    chooseDateTime: "Выбрать дату и время",
    chooseMonth: "Выбрать месяц",
    chooseYear: "Выбрать год",
    previousMonth: "Предыдущий месяц",
    nextMonth: "Следующий месяц",
    previousYear: "Предыдущий год",
    nextYear: "Следующий год",
    previousYears: "Более ранние годы",
    nextYears: "Более поздние годы",
    today: "Сегодня",
    now: "Сейчас",
    clear: "Очистить",
    done: "Готово",
    hours: "Часы",
    minutes: "Минуты",
    time: "Время",
    invalidDate: "Введите дату в формате ДД.ММ.ГГГГ.",
    invalidTime: "Введите время в формате ЧЧ:ММ.",
    invalidDateTime: "Введите дату и время в формате ДД.ММ.ГГГГ ЧЧ:ММ.",
    beforeMin: "Выберите {date} или позже.",
    afterMax: "Выберите {date} или раньше.",
    unavailable: "Эту дату нельзя выбрать.",
  },
  "uz-Cyrl": {
    datePlaceholder: "КК.ОО.ЙЙЙЙ",
    timePlaceholder: "СС:ДД",
    calendar: "Тақвим",
    chooseDate: "Санани танлаш",
    chooseTime: "Вақтни танлаш",
    chooseDateTime: "Сана ва вақтни танлаш",
    chooseMonth: "Ойни танлаш",
    chooseYear: "Йилни танлаш",
    previousMonth: "Олдинги ой",
    nextMonth: "Кейинги ой",
    previousYear: "Олдинги йил",
    nextYear: "Кейинги йил",
    previousYears: "Олдинги йиллар",
    nextYears: "Кейинги йиллар",
    today: "Бугун",
    now: "Ҳозир",
    clear: "Тозалаш",
    done: "Тайёр",
    hours: "Соат",
    minutes: "Дақиқа",
    time: "Вақт",
    invalidDate: "Санани КК.ОО.ЙЙЙЙ кўринишида киритинг.",
    invalidTime: "Вақтни СС:ДД кўринишида киритинг.",
    invalidDateTime: "Сана ва вақтни КК.ОО.ЙЙЙЙ СС:ДД кўринишида киритинг.",
    beforeMin: "{date} ёки ундан кейинги санани танланг.",
    afterMax: "{date} ёки ундан олдинги санани танланг.",
    unavailable: "Бу санани танлаб бўлмайди.",
  },
};
