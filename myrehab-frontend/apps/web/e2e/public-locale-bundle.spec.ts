import { expect, test, type Page, type Response } from '@playwright/test';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';

const locales = [
  { code: 'en', heading: 'Sign in to UzCure' },
  { code: 'uz', heading: 'UzCure tizimiga kirish' },
  { code: 'ru', heading: 'Войти в UzCure' },
  { code: 'uz-Cyrl', heading: 'UzCure тизимига кириш' },
] as const;

/**
 * A key deliberately outside the compact chrome/public dictionaries. Its
 * presence in a downloaded script proves that a full clinical locale corpus
 * reached a page which cannot consume it.
 */
const WORKSPACE_CORPUS_SENTINELS: Record<string, string> = {
  en: en.ptTasksSourceDesc,
  uz: uz.ptTasksSourceDesc,
  ru: ru.ptTasksSourceDesc,
  'uz-Cyrl': uzCyrl.ptTasksSourceDesc,
};

function observeWorkspaceCorpus(page: Page, locale: string) {
  const inspections: Promise<string | null>[] = [];
  const listener = (response: Response) => {
    if (response.request().resourceType() !== 'script') return;
    inspections.push(
      response
        .text()
        .then((body) => (body.includes(WORKSPACE_CORPUS_SENTINELS[locale]) ? response.url() : null))
        .catch(() => null),
    );
  };
  page.on('response', listener);
  return async () => {
    await page.waitForLoadState('networkidle');
    page.off('response', listener);
    return (await Promise.all(inspections)).filter((url): url is string => Boolean(url));
  };
}

for (const locale of locales) {
  test(`public sign-in does not download the clinical ${locale.code} corpus`, async ({ page }) => {
    await page.addInitScript((code) => localStorage.setItem('uzcure.lang', code), locale.code);
    const finishFirstLoad = observeWorkspaceCorpus(page, locale.code);

    await page.goto('/login');
    await expect(page.locator('html')).toHaveAttribute('lang', locale.code);
    await expect(page.getByRole('heading', { name: locale.heading })).toBeVisible();
    expect(await finishFirstLoad()).toEqual([]);

    // The boundary must survive a real hard reload; a client-side transition
    // alone could hide an eager import behind an already-warm module cache.
    const finishReload = observeWorkspaceCorpus(page, locale.code);
    await page.reload();
    await expect(page.locator('html')).toHaveAttribute('lang', locale.code);
    await expect(page.getByRole('heading', { name: locale.heading })).toBeVisible();
    expect(await finishReload()).toEqual([]);
  });
}
