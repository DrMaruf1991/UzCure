import type { LanguageCode } from "@/lib/i18n";

/**
 * Words the rebuilt shared pages say that neither the corpus nor
 * settings-copy.ts can give them.
 *
 * `accountTitle` is new (a patient's Settings navigation card). The rest are
 * the corpus's own translations of the 404 and /specialty pages, carried here
 * because those routes are PUBLIC-scope pages (components/locale-bootstrap.tsx
 * hydrates the workspace corpus only under /dashboard): read through `t()`
 * they fell back to English for every Uzbek and Russian reader. A public page
 * owns a small four-language table instead, like auth-ui-copy.ts does for
 * /password-change. The key names match the corpus keys they came from.
 */
export type SharedUiCopy = {
  /** Heading of a patient's Settings navigation card. */
  accountTitle: string;
  notFoundBody: string;
  notFoundHome: string;
  notFoundTitle: string;
  sharedStateRetry: string;
  specStepChooseFirst: string;
  specStepEyebrow: string;
  specStepGoSignIn: string;
  specStepIntro: string;
  specStepListLabel: string;
  specStepLoadFailed: string;
  specStepLoading: string;
  specStepNoMatch: string;
  specStepRejected: string;
  specStepSave: string;
  specStepSaveAs: string;
  specStepSaveFailed: string;
  specStepSaving: string;
  specStepSearchLabel: string;
  specStepSearchPlaceholder: string;
  specStepShownCount: string;
  specStepSignOut: string;
  specStepSignedOut: string;
  specStepSubAdd: string;
  specStepSubLabel: string;
  specStepSubPlaceholder: string;
  specStepSubRejected: string;
  specStepSubRemove: string;
  specStepTitle: string;
};

export const sharedUiCopy: Record<LanguageCode, SharedUiCopy> = {
  en: {
    accountTitle: "Your account",
    notFoundBody: "This address does not match any page. Nothing was changed.",
    notFoundHome: "Go to the UzCure home page",
    notFoundTitle: "Page not found",
    sharedStateRetry: "Try again",
    specStepChooseFirst: "Choose your specialty from the list to continue.",
    specStepEyebrow: "One step before your workspace",
    specStepGoSignIn: "Sign in",
    specStepIntro: "Choose the specialty you practise. MyHub news, board exams, clinical cases and congresses are selected for it.",
    specStepListLabel: "Your specialty",
    specStepLoadFailed: "The list of specialties could not be loaded.",
    specStepLoading: "Loading the list of specialties…",
    specStepNoMatch: "No specialty matches this search.",
    specStepRejected: "That specialty could not be saved. Choose it again from the list.",
    specStepSave: "Save and continue",
    specStepSaveAs: "Continue as",
    specStepSaveFailed: "Your specialty was not saved. Check your connection and try again.",
    specStepSaving: "Saving…",
    specStepSearchLabel: "Search specialties",
    specStepSearchPlaceholder: "For example: neurologist",
    specStepShownCount: "Shown: {count}",
    specStepSignOut: "Sign out",
    specStepSignedOut: "Sign in to choose your specialty.",
    specStepSubAdd: "Add",
    specStepSubLabel: "Subspecialties (optional)",
    specStepSubPlaceholder: "For example: stroke rehabilitation",
    specStepSubRejected: "One of the subspecialties does not belong to the chosen specialty. Remove it or correct it, then save again.",
    specStepSubRemove: "Remove",
    specStepTitle: "Choose your specialty",
  },
  uz: {
    accountTitle: "Hisobingiz",
    notFoundBody: "Bu manzil hech qanday sahifaga mos kelmaydi. Hech narsa oʻzgartirilmadi.",
    notFoundHome: "UzCure bosh sahifasiga oʻtish",
    notFoundTitle: "Sahifa topilmadi",
    sharedStateRetry: "Qayta urinish",
    specStepChooseFirst: "Davom etish uchun roʻyxatdan mutaxassisligingizni tanlang.",
    specStepEyebrow: "Ish maydoniga bir qadam qoldi",
    specStepGoSignIn: "Kirish",
    specStepIntro: "Faoliyat yuritayotgan mutaxassisligingizni tanlang. MyHub yangiliklari, imtihonlar, klinik holatlar va kongresslar shunga qarab tanlanadi.",
    specStepListLabel: "Mutaxassisligingiz",
    specStepLoadFailed: "Mutaxassisliklar roʻyxatini yuklab boʻlmadi.",
    specStepLoading: "Mutaxassisliklar roʻyxati yuklanmoqda…",
    specStepNoMatch: "Bu soʻrovga mos mutaxassislik topilmadi.",
    specStepRejected: "Bu mutaxassislikni saqlab boʻlmadi. Uni roʻyxatdan qayta tanlang.",
    specStepSave: "Saqlash va davom etish",
    specStepSaveAs: "Davom etish",
    specStepSaveFailed: "Mutaxassisligingiz saqlanmadi. Internet aloqasini tekshirib, qayta urinib koʻring.",
    specStepSaving: "Saqlanmoqda…",
    specStepSearchLabel: "Mutaxassislikni qidirish",
    specStepSearchPlaceholder: "Masalan: nevrolog",
    specStepShownCount: "Koʻrsatilgan: {count}",
    specStepSignOut: "Chiqish",
    specStepSignedOut: "Mutaxassislikni tanlash uchun tizimga kiring.",
    specStepSubAdd: "Qoʻshish",
    specStepSubLabel: "Tor yoʻnalishlar (ixtiyoriy)",
    specStepSubPlaceholder: "Masalan: insultdan keyingi reabilitatsiya",
    specStepSubRejected: "Tor yoʻnalishlardan biri tanlangan mutaxassislikka tegishli emas. Uni oʻchiring yoki tuzating va qayta saqlang.",
    specStepSubRemove: "Oʻchirish",
    specStepTitle: "Mutaxassisligingizni tanlang",
  },
  ru: {
    accountTitle: "Ваша учётная запись",
    notFoundBody: "Этот адрес не соответствует ни одной странице. Ничего не изменено.",
    notFoundHome: "Перейти на главную страницу UzCure",
    notFoundTitle: "Страница не найдена",
    sharedStateRetry: "Повторить",
    specStepChooseFirst: "Чтобы продолжить, выберите свою специальность из списка.",
    specStepEyebrow: "Один шаг до рабочего пространства",
    specStepGoSignIn: "Войти",
    specStepIntro: "Выберите специальность, в которой вы работаете. По ней подбираются новости, экзамены, клинические случаи и конгрессы в MyHub.",
    specStepListLabel: "Ваша специальность",
    specStepLoadFailed: "Не удалось загрузить список специальностей.",
    specStepLoading: "Загружаем список специальностей…",
    specStepNoMatch: "По этому запросу специальностей не найдено.",
    specStepRejected: "Эту специальность не удалось сохранить. Выберите её в списке ещё раз.",
    specStepSave: "Сохранить и продолжить",
    specStepSaveAs: "Продолжить как",
    specStepSaveFailed: "Специальность не сохранена. Проверьте подключение и попробуйте ещё раз.",
    specStepSaving: "Сохраняем…",
    specStepSearchLabel: "Поиск специальности",
    specStepSearchPlaceholder: "Например: невролог",
    specStepShownCount: "Показано: {count}",
    specStepSignOut: "Выйти",
    specStepSignedOut: "Войдите, чтобы выбрать специальность.",
    specStepSubAdd: "Добавить",
    specStepSubLabel: "Узкие специализации (необязательно)",
    specStepSubPlaceholder: "Например: реабилитация после инсульта",
    specStepSubRejected: "Одна из узких специализаций не относится к выбранной специальности. Удалите или исправьте её и сохраните снова.",
    specStepSubRemove: "Удалить",
    specStepTitle: "Выберите свою специальность",
  },
  "uz-Cyrl": {
    accountTitle: "Ҳисобингиз",
    notFoundBody: "Бу манзил ҳеч қандай саҳифага мос келмайди. Ҳеч нарса ўзгартирилмади.",
    notFoundHome: "UzCure бош саҳифасига ўтиш",
    notFoundTitle: "Саҳифа топилмади",
    sharedStateRetry: "Қайта уриниш",
    specStepChooseFirst: "Давом этиш учун рўйхатдан мутахассислигингизни танланг.",
    specStepEyebrow: "Иш майдонига бир қадам қолди",
    specStepGoSignIn: "Кириш",
    specStepIntro: "Фаолият юритаётган мутахассислигингизни танланг. MyHub янгиликлари, имтиҳонлар, клиник ҳолатлар ва конгресслар шунга қараб танланади.",
    specStepListLabel: "Мутахассислигингиз",
    specStepLoadFailed: "Мутахассисликлар рўйхатини юклаб бўлмади.",
    specStepLoading: "Мутахассисликлар рўйхати юкланмоқда…",
    specStepNoMatch: "Бу сўровга мос мутахассислик топилмади.",
    specStepRejected: "Бу мутахассисликни сақлаб бўлмади. Уни рўйхатдан қайта танланг.",
    specStepSave: "Сақлаш ва давом этиш",
    specStepSaveAs: "Давом этиш",
    specStepSaveFailed: "Мутахассислигингиз сақланмади. Интернет алоқасини текшириб, қайта уриниб кўринг.",
    specStepSaving: "Сақланмоқда…",
    specStepSearchLabel: "Мутахассисликни қидириш",
    specStepSearchPlaceholder: "Масалан: невролог",
    specStepShownCount: "Кўрсатилган: {count}",
    specStepSignOut: "Чиқиш",
    specStepSignedOut: "Мутахассисликни танлаш учун тизимга киринг.",
    specStepSubAdd: "Қўшиш",
    specStepSubLabel: "Тор йўналишлар (ихтиёрий)",
    specStepSubPlaceholder: "Масалан: инсультдан кейинги реабилитация",
    specStepSubRejected: "Тор йўналишлардан бири танланган мутахассисликка тегишли эмас. Уни ўчиринг ёки тузатинг ва қайта сақланг.",
    specStepSubRemove: "Ўчириш",
    specStepTitle: "Мутахассислигингизни танланг",
  },
};
