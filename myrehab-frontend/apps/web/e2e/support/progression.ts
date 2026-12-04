/**
 * Reading the progress screen's own statement (src/lib/progression-condition.ts).
 *
 * The screen writes one typed condition on its root; a spec reads it here and
 * turns each copy reference into words through the same tables the screen
 * paints from (the locale files, planRunCopy, the clinical stage labels), so
 * no spec carries an English sentence the product can reword.
 */
import { readFileSync } from 'node:fs';
import path from 'node:path';

import { expect, type Page } from '@playwright/test';

import {
  resolveCopy,
  type CopyRef,
  type ProgressionCondition,
  type ProgressionRow,
} from '../../src/lib/progression-condition';

export type { CopyRef, ProgressionCondition, ProgressionRow };

const bundles = new Map<string, Record<string, string>>();

/** The locale bundle for `lang` (en, ru, uz, uz-Cyrl). */
export function localeBundle(lang = 'en'): Record<string, string> {
  if (!bundles.has(lang)) {
    bundles.set(lang, JSON.parse(readFileSync(path.join(__dirname, '..', '..', 'src/locales', `${lang}.json`), 'utf-8')));
  }
  return bundles.get(lang)!;
}

/** The words a copy reference stands for, in `lang`. */
export function words(ref: CopyRef, lang = 'en'): string {
  const bundle = localeBundle(lang);
  return resolveCopy(ref, lang, (key) => {
    const value = bundle[key];
    if (typeof value !== 'string') throw new Error(`locale ${lang} has no key ${key}`);
    return value;
  });
}

/** A locale copy reference, for comparing with what the condition states. */
export const locale = (key: string): CopyRef => ({ table: 'locale', key });

/* The progress screen that states its condition: the gate's loading
   placeholder also carries data-screen="progress" and states nothing. */
export const progressScreen = (page: Page) => page.locator('[data-screen="progress"][data-progression-condition]');

/** The condition the progress screen states now. */
export async function progression(page: Page): Promise<ProgressionCondition> {
  const statement = await progressScreen(page).getAttribute('data-progression-condition');
  if (!statement) throw new Error('the progress screen states no condition');
  return JSON.parse(statement) as ProgressionCondition;
}

/** The statement once `pick` of it equals `expected` (polled, as the screen follows its record). */
export async function expectProgression<T>(page: Page, pick: (condition: ProgressionCondition) => T, expected: T, timeout?: number) {
  /* Before the first record is read there is no screen, and so no statement yet. */
  await expect.poll(async () => {
    try { return pick(await progression(page)); } catch { return undefined; }
  }, { timeout }).toEqual(expected);
  return progression(page);
}

/** The row with `id`, from a condition. */
export function row(condition: ProgressionCondition, id: string): ProgressionRow {
  const found = condition.rows.list.find((item) => item.id === id);
  if (!found) throw new Error(`no row ${id} in ${condition.rows.list.map((item) => item.id).join(',')}`);
  return found;
}

/** The row states, in order, in the product's own vocabulary (DialSegmentState). */
export const rowStates = (condition: ProgressionCondition) => condition.rows.list.map((item) => item.state).join(',');

/** The count the dial prints, as "done/total", or null when the record cannot establish it. */
export const countOf = (condition: ProgressionCondition) => (condition.count ? `${condition.count.done}/${condition.count.total}` : null);
