import type { Counted } from '@/lib/i18n/counted';
import type { PlanReviewQueueLanguage } from './plan-review-queue-copy';

/* The review task panel's own words (UI-R1/R4, 2026-10-11), and the exercise
   row's (UI-R2/R3). Clinical content is never here: every sentence below is
   interface copy; the plan's and the server's words are read from the record. */
type Copy = {
  panel: string; openPanel: string; closePanel: string; goTo: string;
  showMore: string; showLess: string; evidenceArea: string; evidenceItems: string;
  mediaGroup: string; mediaGroupHint: string; acceptAll: string; undoAll: string; accept: string; undo: string;
  accepted: string; pendingAnswer: string; addVideo: string; decideInForm: string;
  details: string; notes: string; noteMarker: string; editLength: string; toState: string; actions: string; watch: string; noVideo: string; notRequired: string;
  avoidIf: string; inlineSaving: string; inlineSave: string; draft: string; adjusted: string;
  /* A number and the words it counts are one counted message (lib/i18n/counted.ts, root CG). */
  guidanceN: string; daysN: Counted; repsN: Counted; holdN: string; minutesN: string; restN: string; setsN: Counted;
  units: Record<'sets' | 'reps' | 'hold_seconds' | 'duration_minutes' | 'rest_seconds' | 'days_per_week', string>;
  mediaAwaitingApproval: string; mediaDelivered: string; mediaChecking: string; mediaReview: string;
  mediaQuarantined: string; mediaQuarantinedGeneric: string;
};

const en: Copy = {
  guidanceN: 'Guidance · {n}', daysN: { one: '{n} day a week', other: '{n} days a week' }, repsN: { one: '{n} rep', other: '{n} reps' }, holdN: 'hold {n} s', minutesN: '{n} min', restN: 'rest {n} s', setsN: { one: '{n} set', other: '{n} sets' },
  units: { sets: 'sets', reps: 'reps', hold_seconds: 's hold', duration_minutes: 'min', rest_seconds: 's rest', days_per_week: 'days/wk' },
  mediaAwaitingApproval: 'Doctor-added · sent at approval', mediaDelivered: 'With the approved plan', mediaChecking: 'Checking the video…', mediaReview: 'Review video',
  mediaQuarantined: 'Video not usable', mediaQuarantinedGeneric: 'This video cannot be used for the patient. The exercise stays in the plan.',
  panel: 'Review tasks', openPanel: 'Review tasks', closePanel: 'Close review tasks', goTo: 'Show in plan',
  showMore: 'Show {n} more', showLess: 'Show fewer', evidenceArea: 'Evidence not read', evidenceItems: 'Concerns',
  mediaGroup: 'Exercises without a demonstration video', mediaGroupHint: 'Each answer is sent with the approval.',
  acceptAll: 'Accept all without video', undoAll: 'Undo all', accept: 'Accept without video', undo: 'Undo',
  accepted: 'Accepted without a video', pendingAnswer: 'Sent with the approval', addVideo: 'Add video',
  decideInForm: 'Decided in the approval form', details: 'Details', notes: 'Evidence notes ({n})', noteMarker: 'Review note', editLength: 'Edit programme length', toState: '{n} to state', actions: 'Exercise actions',
  watch: 'Watch demonstration', noVideo: 'No video', notRequired: 'Video not required', avoidIf: 'Do not do if',
  inlineSaving: 'Saving…', inlineSave: 'Save', draft: 'Draft', adjusted: 'Adjusted at generation',
};
const ru: Copy = {
  guidanceN: 'Рекомендации · {n}', daysN: { one: '{n} дн. в неделю', few: '{n} дн. в неделю', many: '{n} дн. в неделю', other: '{n} дн. в неделю' }, repsN: { one: '{n} повт.', few: '{n} повт.', many: '{n} повт.', other: '{n} повт.' }, holdN: 'удерж. {n} с', minutesN: '{n} мин', restN: 'отдых {n} с', setsN: { one: '{n} подх.', few: '{n} подх.', many: '{n} подх.', other: '{n} подх.' },
  units: { sets: 'подх.', reps: 'повт.', hold_seconds: 'с удерж.', duration_minutes: 'мин', rest_seconds: 'с отдыха', days_per_week: 'дн./нед.' },
  mediaAwaitingApproval: 'Добавлено врачом · будет отправлено при утверждении', mediaDelivered: 'Вместе с утверждённым планом', mediaChecking: 'Видео проверяется…', mediaReview: 'Просмотреть видео',
  mediaQuarantined: 'Видео нельзя использовать', mediaQuarantinedGeneric: 'Это видео нельзя использовать для пациента. Упражнение остаётся в плане.',
  panel: 'Задачи проверки', openPanel: 'Задачи проверки', closePanel: 'Закрыть задачи проверки', goTo: 'Показать в плане',
  showMore: 'Показать ещё {n}', showLess: 'Свернуть', evidenceArea: 'Доказательства не получены', evidenceItems: 'Касается',
  mediaGroup: 'Упражнения без демонстрационного видео', mediaGroupHint: 'Каждый ответ отправляется вместе с утверждением.',
  acceptAll: 'Принять все без видео', undoAll: 'Отменить все', accept: 'Принять без видео', undo: 'Отменить',
  accepted: 'Принято без видео', pendingAnswer: 'Будет отправлено с утверждением', addVideo: 'Добавить видео',
  decideInForm: 'Решается в форме утверждения', details: 'Подробнее', notes: 'Заметки о доказательствах ({n})', noteMarker: 'Заметка проверки', editLength: 'Изменить длительность программы', toState: 'Указать: {n}', actions: 'Действия с упражнением',
  watch: 'Смотреть демонстрацию', noVideo: 'Нет видео', notRequired: 'Видео не требуется', avoidIf: 'Не выполнять, если',
  inlineSaving: 'Сохранение…', inlineSave: 'Сохранить', draft: 'Черновик', adjusted: 'Изменено при создании',
};
const uz: Copy = {
  guidanceN: 'Tavsiyalar · {n}', daysN: { one: 'haftasiga {n} kun', other: 'haftasiga {n} kun' }, repsN: { one: '{n} marta', other: '{n} marta' }, holdN: '{n} s ushlab turish', minutesN: '{n} daq', restN: '{n} s dam', setsN: { one: '{n} toʻplam', other: '{n} toʻplam' },
  units: { sets: 'toʻplam', reps: 'marta', hold_seconds: 's ushlash', duration_minutes: 'daq', rest_seconds: 's dam', days_per_week: 'kun/hafta' },
  mediaAwaitingApproval: 'Shifokor qoʻshgan · tasdiqlashda yuboriladi', mediaDelivered: 'Tasdiqlangan reja bilan', mediaChecking: 'Video tekshirilmoqda…', mediaReview: 'Videoni koʻrish',
  mediaQuarantined: 'Videodan foydalanib boʻlmaydi', mediaQuarantinedGeneric: 'Bu videodan bemor uchun foydalanib boʻlmaydi. Mashq rejada qoladi.',
  panel: 'Tekshiruv vazifalari', openPanel: 'Tekshiruv vazifalari', closePanel: 'Tekshiruv vazifalarini yopish', goTo: 'Rejada koʻrsatish',
  showMore: 'Yana {n} tasini koʻrsatish', showLess: 'Yigʻish', evidenceArea: 'Dalillar olinmadi', evidenceItems: 'Tegishli',
  mediaGroup: 'Namoyish videosi yoʻq mashqlar', mediaGroupHint: 'Har bir javob tasdiqlash bilan birga yuboriladi.',
  acceptAll: 'Barchasini videosiz qabul qilish', undoAll: 'Barchasini bekor qilish', accept: 'Videosiz qabul qilish', undo: 'Bekor qilish',
  accepted: 'Videosiz qabul qilingan', pendingAnswer: 'Tasdiqlash bilan yuboriladi', addVideo: 'Video qoʻshish',
  decideInForm: 'Tasdiqlash shaklida hal qilinadi', details: 'Batafsil', notes: 'Dalillar boʻyicha qaydlar ({n})', noteMarker: 'Tekshiruv qaydi', editLength: 'Dastur davomiyligini oʻzgartirish', toState: 'Koʻrsatilishi kerak: {n}', actions: 'Mashq amallari',
  watch: 'Namoyishni koʻrish', noVideo: 'Video yoʻq', notRequired: 'Video talab qilinmaydi', avoidIf: 'Bajarmang, agar',
  inlineSaving: 'Saqlanmoqda…', inlineSave: 'Saqlash', draft: 'Qoralama', adjusted: 'Yaratishda oʻzgartirilgan',
};
const cyrl: Copy = {
  guidanceN: 'Тавсиялар · {n}', daysN: { one: 'ҳафтасига {n} кун', other: 'ҳафтасига {n} кун' }, repsN: { one: '{n} марта', other: '{n} марта' }, holdN: '{n} с ушлаб туриш', minutesN: '{n} дақ', restN: '{n} с дам', setsN: { one: '{n} тўплам', other: '{n} тўплам' },
  units: { sets: 'тўплам', reps: 'марта', hold_seconds: 'с ушлаш', duration_minutes: 'дақ', rest_seconds: 'с дам', days_per_week: 'кун/ҳафта' },
  mediaAwaitingApproval: 'Шифокор қўшган · тасдиқлашда юборилади', mediaDelivered: 'Тасдиқланган режа билан', mediaChecking: 'Видео текширилмоқда…', mediaReview: 'Видеони кўриш',
  mediaQuarantined: 'Видеодан фойдаланиб бўлмайди', mediaQuarantinedGeneric: 'Бу видеодан бемор учун фойдаланиб бўлмайди. Машқ режада қолади.',
  panel: 'Текширув вазифалари', openPanel: 'Текширув вазифалари', closePanel: 'Текширув вазифаларини ёпиш', goTo: 'Режада кўрсатиш',
  showMore: 'Яна {n} тасини кўрсатиш', showLess: 'Йиғиш', evidenceArea: 'Далиллар олинмади', evidenceItems: 'Тегишли',
  mediaGroup: 'Намойиш видеоси йўқ машқлар', mediaGroupHint: 'Ҳар бир жавоб тасдиқлаш билан бирга юборилади.',
  acceptAll: 'Барчасини видеосиз қабул қилиш', undoAll: 'Барчасини бекор қилиш', accept: 'Видеосиз қабул қилиш', undo: 'Бекор қилиш',
  accepted: 'Видеосиз қабул қилинган', pendingAnswer: 'Тасдиқлаш билан юборилади', addVideo: 'Видео қўшиш',
  decideInForm: 'Тасдиқлаш шаклида ҳал қилинади', details: 'Батафсил', notes: 'Далиллар бўйича қайдлар ({n})', noteMarker: 'Текширув қайди', editLength: 'Дастур давомийлигини ўзгартириш', toState: 'Кўрсатилиши керак: {n}', actions: 'Машқ амаллари',
  watch: 'Намойишни кўриш', noVideo: 'Видео йўқ', notRequired: 'Видео талаб қилинмайди', avoidIf: 'Бажарманг, агар',
  inlineSaving: 'Сақланмоқда…', inlineSave: 'Сақлаш', draft: 'Қоралама', adjusted: 'Яратишда ўзгартирилган',
};

export const PLAN_REVIEW_TASKS_COPY: Record<PlanReviewQueueLanguage, Copy> = { en, ru, uz, 'uz-Cyrl': cyrl, uz_cyrl: cyrl };
