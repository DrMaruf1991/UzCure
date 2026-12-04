import type { LanguageCode } from "@/lib/i18n";

type Copy = readonly [string, string, string, string];
const languageIndex: Record<LanguageCode, number> = { en: 0, ru: 1, uz: 2, 'uz-Cyrl': 3 };

/** Stable API approval/edit/rejection reasons, not clinical decision rules.
 * Order of each translation tuple: English, Russian, Uzbek Latin, Uzbek Cyrillic. */
export { PLAN_REFUSAL_COPY } from './generated/plan-refusal-locale-copy';
import { PLAN_REFUSAL_COPY } from './generated/plan-refusal-locale-copy';

export const REFUSAL_DETAIL_COPY = {
  unknown: ['The server’s reason is not recognized by this interface. Reload the saved plan; contact your administrator if this continues.', 'Причина сервера не распознана этим интерфейсом. Обновите сохранённый план; если отказ повторится, обратитесь к администратору.', 'Server sababi bu interfeysga tanish emas. Saqlangan rejani yangilang; takrorlansa, administratorga murojaat qiling.', 'Сервер сабаби бу интерфейсга таниш эмас. Сақланган режани янгиланг; такрорланса, администраторга мурожаат қилинг.'],
  revisions: ['Reviewed revision: {reviewed}. Current revision: {current}.', 'Проверенная редакция: {reviewed}. Текущая редакция: {current}.', 'Koʻrib chiqilgan tahrir: {reviewed}. Joriy tahrir: {current}.', 'Кўриб чиқилган таҳрир: {reviewed}. Жорий таҳрир: {current}.'],
  fields: ['Fields to review', 'Поля для проверки', 'Tekshiriladigan maydonlar', 'Текшириладиган майдонлар'],
  unknownField: ['Field not recognized by this interface', 'Поле не распознано интерфейсом', 'Interfeysga tanish boʻlmagan maydon', 'Интерфейсга таниш бўлмаган майдон'],
  required: ['A required value is missing.', 'Нет обязательного значения.', 'Majburiy qiymat kiritilmagan.', 'Мажбурий қиймат киритилмаган.'],
  invalidType: ['The value has an invalid format.', 'Недопустимый формат значения.', 'Qiymat formati yaroqsiz.', 'Қиймат формати яроқсиз.'],
  invalidValue: ['The value did not pass server validation. Check the indicated field.', 'Значение не прошло проверку сервера. Проверьте указанное поле.', 'Qiymat server tekshiruvidan oʻtmadi. Koʻrsatilgan maydonni tekshiring.', 'Қиймат сервер текширувидан ўтмади. Кўрсатилган майдонни текширинг.'],
  response: ['Response details', 'Сведения об ответе', 'Javob tafsilotlari', 'Жавоб тафсилотлари'],
  code: ['Response code', 'Код ответа', 'Javob kodi', 'Жавоб коди'],
  /* PRESENTATION_NOT_READY with PresentationDetails{language, state}: which
     language version blocks approval, and why (ASTRA-06). */
  presentationBlocked: ['The {language} version of the plan is {state}. Approval and delivery stay unavailable until all four language versions are ready.', 'Версия плана на языке «{language}» {state}. Утверждение и отправка недоступны, пока не готовы все четыре языковые версии.', 'Rejaning «{language}» tilidagi versiyasi {state}. Barcha toʻrt til versiyasi tayyor boʻlmaguncha tasdiqlash va yuborish mavjud emas.', 'Режанинг «{language}» тилидаги версияси {state}. Барча тўрт тил версияси тайёр бўлмагунча тасдиқлаш ва юбориш мавжуд эмас.'],
  /* PRESENTATION_TEXT_HELD with HeldSentencesDetails{language, paths} (owner decision 2, 2026-10-16):
     the language is delivered with sentences the independent check did not confirm; they are
     confirmed or rewritten before approval. */
  heldSentencesBlocked: ['The {language} version of the plan holds sentences the independent check did not confirm ({count}). Confirm or rewrite them before approval and delivery.', 'Версия плана на языке «{language}» содержит предложения, не подтверждённые независимой проверкой ({count}). Подтвердите или перепишите их до утверждения и отправки.', 'Rejaning {language} versiyasida mustaqil tekshiruv tasdiqlamagan jumlalar bor ({count}). Tasdiqlash va yuborishdan oldin ularni tasdiqlang yoki qayta yozing.', 'Режанинг {language} версиясида мустақил текширув тасдиқламаган жумлалар бор ({count}). Тасдиқлаш ва юборишдан олдин уларни тасдиқланг ёки қайта ёзинг.'],
  /* EDIT_TEXT_WRONG_SCRIPT with HeldSentencesDetails{language, paths}: the text the doctor saved is not in the language it is
     declared in (the view's, or the one chosen under "Written in"); nothing was saved. {language} is that language. */
  wrongScriptSentences: ['Some of the text you wrote is not in {language} ({count}). Switch the view to the language you wrote in, or write it in {language}, then save again.', 'Часть написанного вами текста не на языке «{language}» ({count}). Переключите версию на язык, на котором вы писали, или напишите текст на языке «{language}», затем сохраните снова.', 'Siz yozgan matnning bir qismi {language} tilida emas ({count}). Versiyani yozgan tilingizga almashtiring yoki matnni {language} tilida yozing, soʻng yana saqlang.', 'Сиз ёзган матннинг бир қисми {language} тилида эмас ({count}). Версияни ёзган тилингизга алмаштиринг ёки матнни {language} тилида ёзинг, сўнг яна сақланг.'],
  /* the same refusal when it answers the unconfirmed-sentences panel's Save, where the language can be chosen under "Written in" and the other views are withheld */
  wrongScriptSentencesPanel: ['Some of the text you wrote is not in {language} ({count}). Choose the language you wrote it in under “Written in”, or write it in {language}, then save again.', 'Часть написанного вами текста не на языке «{language}» ({count}). Выберите язык, на котором вы писали, в поле «Написано на языке» или напишите текст на языке «{language}», затем сохраните снова.', 'Siz yozgan matnning bir qismi {language} tilida emas ({count}). «Yozilgan til» maydonida yozgan tilingizni tanlang yoki matnni {language} tilida yozing, soʻng yana saqlang.', 'Сиз ёзган матннинг бир қисми {language} тилида эмас ({count}). «Ёзилган тил» майдонида ёзган тилингизни танланг ёки матнни {language} тилида ёзинг, сўнг яна сақланг.'],
  reviewPresentationBlocked: ["The doctor's review in {language} is {state}. Approval and delivery stay unavailable until this review is ready.", 'Версия раздела для врача на языке «{language}» {state}. Утверждение и отправка недоступны, пока этот раздел не готов.', 'Shifokor uchun koʻrikning «{language}» tilidagi versiyasi {state}. Bu koʻrik tayyor boʻlmaguncha tasdiqlash va yuborish mavjud emas.', 'Шифокор учун кўрикнинг «{language}» тилидаги версияси {state}. Бу кўрик тайёр бўлмагунча тасдиқлаш ва юбориш мавжуд эмас.'],
} as const satisfies Record<string, Copy>;

/** The four plan languages, as the engine names them (review_schemas.PresentationDetails.language). */
export const PRESENTATION_LANGUAGE_COPY = {
  en: ['English', 'английский', 'ingliz', 'инглиз'],
  ru: ['Russian', 'русский', 'rus', 'рус'],
  uz: ['Uzbek (Latin)', 'узбекский (латиница)', 'oʻzbek (lotin)', 'ўзбек (лотин)'],
  'uz-cyrl': ['Uzbek (Cyrillic)', 'узбекский (кириллица)', 'oʻzbek (kirill)', 'ўзбек (кирилл)'],
} as const satisfies Record<string, Copy>;

/** Why a language version is not ready (review_schemas.PresentationDetails.state;
    presentation_authority.presentation_blocker). Read after "is". */
export const PRESENTATION_STATE_COPY = {
  /* The rail names every language version's state in words (Astra C28 F7: READY
     reached the screen reader as the raw enum while MISSING was localized). */
  READY: ['ready', 'готова', 'tayyor', 'тайёр'],
  MISSING: ['not prepared', 'не подготовлена', 'tayyorlanmagan', 'тайёрланмаган'],
  UNVERIFIED: ['prepared but not verified', 'подготовлена, но не проверена', 'tayyorlangan, lekin tekshirilmagan', 'тайёрланган, лекин текширилмаган'],
  BUDGET_EXHAUSTED: ['not prepared: this generation’s translation limit was used up', 'не подготовлена: лимит переводов этой генерации исчерпан', 'tayyorlanmagan: ushbu generatsiyaning tarjima limiti tugagan', 'тайёрланмаган: ушбу генерациянинг таржима лимити тугаган'],
  STALE: ['out of date: it belongs to an earlier version of the plan', 'устарела: она относится к прежней редакции плана', 'eskirgan: u rejaning oldingi tahririga tegishli', 'эскирган: у режанинг олдинги таҳририга тегишли'],
  INVALID: ['unusable: it did not pass the server’s checks', 'непригодна: она не прошла проверку сервера', 'yaroqsiz: u server tekshiruvidan oʻtmagan', 'яроқсиз: у сервер текширувидан ўтмаган'],
} as const satisfies Record<string, Copy>;

export function localizedRefusalCopy(copy: Copy, lang: LanguageCode): string { return copy[languageIndex[lang]]; }
export function planRefusalReasonText(reason: string, lang: LanguageCode): string {
  return localizedRefusalCopy(Object.hasOwn(PLAN_REFUSAL_COPY, reason) ? PLAN_REFUSAL_COPY[reason as keyof typeof PLAN_REFUSAL_COPY] : REFUSAL_DETAIL_COPY.unknown, lang);
}

export const REFUSAL_FIELD_COPY = {
  diagnosis_short: ['Diagnosis', 'Диагноз', 'Tashxis', 'Ташхис'],
  phases: ['Phases', 'Этапы', 'Bosqichlar', 'Босқичлар'],
  exercises: ['Exercises', 'Упражнения', 'Mashqlar', 'Машқлар'],
  medication_schedule: ['Medication schedule', 'Расписание лекарств', 'Dori jadvali', 'Дори жадвали'],
  dose_times: ['Dose times', 'Время приёма', 'Qabul vaqtlari', 'Қабул вақтлари'],
  dose: ['Dose', 'Доза', 'Doza', 'Доза'],
  medication: ['Medicine', 'Лекарство', 'Dori', 'Дори'],
  red_flags: ['Red flags', 'Тревожные признаки', 'Xavfli belgilar', 'Хавфли белгилар'],
  goals: ['Goals', 'Цели', 'Maqsadlar', 'Мақсадлар'],
  goal: ['Goal', 'Цель', 'Maqsad', 'Мақсад'],
  text: ['Text', 'Текст', 'Matn', 'Матн'],
  sets: ['Sets', 'Подходы', 'Toʻplamlar', 'Тўпламлар'],
  reps: ['Repetitions', 'Повторения', 'Takrorlar', 'Такрорлар'],
  duration_minutes: ['Duration in minutes', 'Продолжительность в минутах', 'Davomiylik, daqiqa', 'Давомийлик, дақиқа'],
  duration_days: ['Duration in days', 'Продолжительность в днях', 'Davomiylik, kun', 'Давомийлик, кун'],
  duration_weeks: ['Duration in weeks', 'Продолжительность в неделях', 'Davomiylik, hafta', 'Давомийлик, ҳафта'],
  precautions: ['Precautions', 'Меры предосторожности', 'Ehtiyot choralari', 'Эҳтиёт чоралари'],
  contraindications: ['Contraindications', 'Противопоказания', 'Qarshi koʻrsatmalar', 'Қарши кўрсатмалар'],
  monitoring: ['Monitoring', 'Наблюдение', 'Kuzatuv', 'Кузатув'],
  safety_alerts: ['Safety alerts', 'Предупреждения', 'Xavfsizlik ogohlantirishlari', 'Хавфсизлик огоҳлантиришлари'],
  diet_plan: ['Nutrition', 'Питание', 'Ovqatlanish', 'Овқатланиш'],
  frequency: ['Frequency', 'Частота', 'Takrorlanish tezligi', 'Такрорланиш тезлиги'],
  instructions: ['Instructions', 'Инструкции', 'Koʻrsatmalar', 'Кўрсатмалар'],
  laterality: ['Side', 'Сторона', 'Tomon', 'Томон'],
  weight_bearing: ['Weight-bearing', 'Опорная нагрузка', 'Tayanish yuklamasi', 'Таяниш юкламаси'],
  intensity: ['Intensity', 'Интенсивность', 'Jadallik', 'Жадаллик'],
  progression: ['Progression', 'Прогрессия', 'Rivojlanish', 'Ривожланиш'],
  regression: ['When to reduce the load', 'Когда уменьшить нагрузку', 'Yuklamani qachon kamaytirish', 'Юкламани қачон камайтириш'],
  notes: ['Notes', 'Примечания', 'Izohlar', 'Изоҳлар'],
  findings: ['Findings', 'Замечания', 'Qaydlar', 'Қайдлар'],
  metadata: ['Plan details', 'Сведения о плане', 'Reja tafsilotlari', 'Режа тафсилотлари'],
  plan_metadata: ['Plan details', 'Сведения о плане', 'Reja tafsilotlari', 'Режа тафсилотлари'],
  total_duration_weeks: ['Total duration in weeks', 'Общая продолжительность в неделях', 'Umumiy davomiylik, hafta', 'Умумий давомийлик, ҳафта'],
  total_duration_days: ['Total duration in days', 'Общая продолжительность в днях', 'Umumiy davomiylik, kun', 'Умумий давомийлик, кун'],
  duration: ['Duration', 'Продолжительность', 'Davomiylik', 'Давомийлик'],
  start_date: ['Start date', 'Дата начала', 'Boshlanish sanasi', 'Бошланиш санаси'],
  /* The exercise prescription fields the engine names in REQUIRED_SECTION_BLANK
     paths (Astra C28 F2: phases.0.exercises.0.days_per_week read "Field not
     recognized by this interface"). The words are the exercise row's own labels
     (locales planDoseDaysLabel, planDoseHoldLabel, planDoseRestLabel,
     planExAssistance, planExName). */
  phase_name: ['Phase name', 'Название этапа', 'Bosqich nomi', 'Босқич номи'],
  days_per_week: ['Days a week', 'Дней в неделю', 'Haftada kun', 'Ҳафтада кун'],
  hold_seconds: ['Hold (s)', 'Удержание (с)', 'Ushlab turish (s)', 'Ушлаб туриш (с)'],
  rest_seconds: ['Rest (s)', 'Отдых (с)', 'Dam olish (s)', 'Дам олиш (с)'],
  assistance_level: ['Assistance', 'Помощь', 'Yordam', 'Ёрдам'],
  /* The sentence fields a doctor's wrong-language text can sit in (EDIT_TEXT_WRONG_SCRIPT, the unconfirmed-sentence panel). */
  drug_interactions: ['Drug interactions', 'Лекарственные взаимодействия', 'Dorilarning oʻzaro taʼsiri', 'Дориларнинг ўзаро таъсири'],
  title: ['Title', 'Заголовок', 'Sarlavha', 'Сарлавҳа'],
  description: ['Description', 'Описание', 'Tavsif', 'Тавсиф'],
  detail: ['Detail', 'Подробности', 'Tafsilot', 'Тафсилот'],
  alert: ['Alert', 'Предупреждение', 'Ogohlantirish', 'Огоҳлантириш'],
  name: ['Exercise', 'Упражнение', 'Mashq qilish', 'Машқ қилиш'],
} as const satisfies Record<string, Copy>;
