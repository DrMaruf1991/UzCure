import type { LanguageCode } from './i18n';

export const EXERCISE_VIDEO_REPLACE_COPY: Record<LanguageCode, string> = {
  en: 'Replace video', ru: 'Заменить видео', uz: 'Videoni almashtirish', 'uz-Cyrl': 'Видеони алмаштириш',
};

export const EXERCISE_VIDEO_SEGMENT_ERROR: Record<LanguageCode, string> = {
  en: 'This video cannot seek to the supplied segment. The segment could not be opened.',
  ru: 'В этом видео нельзя перейти к указанному фрагменту. Не удалось открыть фрагмент.',
  uz: 'Bu videoda koʻrsatilgan parchaga oʻtib boʻlmaydi. Parcha ochilmadi.',
  'uz-Cyrl': 'Бу видеода кўрсатилган парчага ўтиб бўлмайди. Парча очилмади.',
};

/** Shown beside a disabled "Use this demonstration" until the doctor has played the preview. */
export const EXERCISE_VIDEO_INSPECT_HINT: Record<LanguageCode, string> = {
  en: 'Play the demonstration to review it before using it.',
  ru: 'Воспроизведите демонстрацию, чтобы просмотреть её перед использованием.',
  uz: 'Foydalanishdan oldin koʻrib chiqish uchun namoyishni ijro eting.',
  'uz-Cyrl': 'Фойдаланишдан олдин кўриб чиқиш учун намойишни ижро этинг.',
};

type Copy = { title: string; preview: string; stored: string; doctor: string; registry: string; source: string; play: string; pause: string; fullscreen: string; close: string; expand: string; loading: string; retry: string; playbackFailed: string; fullscreenFailed: string; segment: string };
export const EXERCISE_VIDEO_VIEWER_COPY: Record<LanguageCode, Copy> = {
  en: { title: 'Exercise demonstration', preview: 'Preview — not attached to the plan', stored: 'Plan demonstration', doctor: 'Doctor-confirmed demonstration', registry: 'Registry demonstration', source: 'Video source', play: 'Play', pause: 'Pause', fullscreen: 'Full screen', close: 'Close video', expand: 'Open large viewer', loading: 'Loading demonstration…', retry: 'Try again', playbackFailed: 'The video could not play. Try again.', fullscreenFailed: 'Full screen is unavailable in this browser. The large viewer remains open.', segment: 'Supplied video segment' },
  ru: { title: 'Демонстрация упражнения', preview: 'Предпросмотр — видео не прикреплено к плану', stored: 'Видео из плана', doctor: 'Видео, подтверждённое врачом', registry: 'Видео из реестра', source: 'Источник видео', play: 'Воспроизвести', pause: 'Пауза', fullscreen: 'На весь экран', close: 'Закрыть видео', expand: 'Открыть большой просмотр', loading: 'Загрузка демонстрации…', retry: 'Повторить', playbackFailed: 'Не удалось воспроизвести видео. Попробуйте ещё раз.', fullscreenFailed: 'Полноэкранный режим недоступен в этом браузере. Большое окно просмотра остаётся открытым.', segment: 'Указанный фрагмент видео' },
  uz: { title: 'Mashq namoyishi', preview: 'Oldindan koʻrish — video rejaga biriktirilmagan', stored: 'Rejadagi video', doctor: 'Shifokor tasdiqlagan video', registry: 'Reyestrdagi video', source: 'Video manbasi', play: 'Ijro etish', pause: 'Toʻxtatib turish', fullscreen: 'Toʻliq ekran', close: 'Videoni yopish', expand: 'Katta oynada ochish', loading: 'Namoyish yuklanmoqda…', retry: 'Qayta urinish', playbackFailed: 'Videoni ijro etib boʻlmadi. Qayta urinib koʻring.', fullscreenFailed: 'Bu brauzerda toʻliq ekran rejimi mavjud emas. Katta koʻrish oynasi ochiq qoladi.', segment: 'Koʻrsatilgan video parchasi' },
  'uz-Cyrl': { title: 'Машқ намойиши', preview: 'Олдиндан кўриш — видео режага бириктирилмаган', stored: 'Режадаги видео', doctor: 'Шифокор тасдиқлаган видео', registry: 'Реестрдаги видео', source: 'Видео манбаси', play: 'Ижро этиш', pause: 'Тўхтатиб туриш', fullscreen: 'Тўлиқ экран', close: 'Видеони ёпиш', expand: 'Катта ойнада очиш', loading: 'Намойиш юкланмоқда…', retry: 'Қайта уриниш', playbackFailed: 'Видеони ижро этиб бўлмади. Қайта уриниб кўринг.', fullscreenFailed: 'Бу браузерда тўлиқ экран режими мавжуд эмас. Катта кўриш ойнаси очиқ қолади.', segment: 'Кўрсатилган видео парчаси' },
};
