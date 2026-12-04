import type { LanguageCode } from './i18n';

export const PLAN_MEDIA_REVIEW_COPY: Record<LanguageCode, { pending: string; undo: string }> = {
  en: { pending: 'Selected, not yet recorded. Sent with the approval request.', undo: 'Undo pending answer' },
  ru: { pending: 'Выбрано, но ещё не сохранено. Будет отправлено с запросом на утверждение.', undo: 'Отменить выбранный ответ' },
  uz: { pending: 'Tanlandi, hali qayd etilmadi. Tasdiqlash soʻrovi bilan yuboriladi.', undo: 'Tanlangan javobni bekor qilish' },
  'uz-Cyrl': { pending: 'Танланди, ҳали қайд этилмади. Тасдиқлаш сўрови билан юборилади.', undo: 'Танланган жавобни бекор қилиш' },
};
