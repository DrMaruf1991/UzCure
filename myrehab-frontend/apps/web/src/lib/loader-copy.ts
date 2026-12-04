import type { LanguageCode } from '@/lib/i18n';

/**
 * The page loader's two strings, on their own so the clinical workspace can
 * show the same loader as the landing page without bundling the landing's
 * ~200-string table (uzcure-copy.ts reads its `loader` entries from here).
 */
export type LoaderCopy = {
  loading: string;
  /** Read out by screen readers; the visible label is `loading` + dots. */
  ariaLabel: string;
};

export const loaderCopy: Record<LanguageCode, LoaderCopy> = {
  uz: { loading: 'Yuklanmoqda', ariaLabel: 'Sahifa yuklanmoqda' },
  ru: { loading: 'Загрузка', ariaLabel: 'Страница загружается' },
  'uz-Cyrl': { loading: 'Юкланмоқда', ariaLabel: 'Саҳифа юкланмоқда' },
  en: { loading: 'Loading', ariaLabel: 'Page loading' },
};
