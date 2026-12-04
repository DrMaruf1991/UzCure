import { expect, test, type Page, type Response } from '@playwright/test';

import { SEVERITY_VOCAB, SEVERITY_UNKNOWN } from '../src/lib/i18n/enum';
import { workspaceStorageState } from './support/workspace-session';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';

/**
 * THE DEFECT THIS CLOSES — doctor Clinical Inbox, mandate §3 defect 11.
 *
 * Measured on the live product: the severity filter strip read
 * "High 15 · Critical 6 · Routine 4" while every card above the fold carried a
 * different severity. Both cannot describe the same list, and the screen was
 * presenting them as if they did.
 *
 * Reproduced against the live local API, no stub (2026-09-18):
 *
 *   GET /api/inbox/unread-count
 *     {"unread_count":8,"unresolved_alert_count":0,"by_severity":{"normal":8}}
 *   GET /api/inbox/?status_filter=all&lang=en&page=1&limit=24
 *     total=24, 24 rows, of which the FIRST SIXTEEN are severity "high"
 *
 * Two truthful server answers about two DIFFERENT populations. The strip was
 * built from `unread.by_severity` — unread items only — while the list it
 * filters is drawn with `status_filter=all` and ordered severity-first, so:
 *
 *   * a severity present in the list but fully read HAS NO CHIP AT ALL
 *     (16 "High" cards on screen, no "High" chip),
 *   * a chip's number never predicted the number of rows pressing it produced
 *     ("High · 10 unread" returned 16 rows).
 *
 * The rule this file enforces is the product's truth invariant applied to a
 * control: A FILTER MAY NOT STATE A COUNT THAT IS NOT THE COUNT OF WHAT IT
 * SELECTS. Both halves are asserted against the server's own answer for the
 * very request the press issued, so the assertion cannot drift with the data.
 *
 * Runs against the live local API with a real doctor session — the counts and
 * the rows must come from the same server, or the comparison proves nothing.
 */

const apiBase = (process.env.NEXT_PUBLIC_API_BASE_URL ?? 'http://127.0.0.1:8123/api').replace(/\/$/, '');

const CORPUS: Record<string, Record<string, string>> = {
  en: en as Record<string, string>,
  ru: ru as Record<string, string>,
  uz: uz as Record<string, string>,
  'uz-Cyrl': uzCyrl as Record<string, string>,
};

/** The label the screen must print for a server severity, in one language. */
function expectedSeverityLabel(value: string | null | undefined, lang: string): string {
  const messages = CORPUS[lang] ?? CORPUS.en;
  const entry = SEVERITY_VOCAB[String(value ?? '').trim().toLowerCase()] ?? SEVERITY_UNKNOWN;
  return messages[entry[0]] ?? CORPUS.en[entry[0]] ?? entry[1];
}

type FeedItem = { item_id: string; severity: string; title: string; is_read: boolean; is_resolved: boolean };
type SeverityTotal = { severity: string; total: number; unread: number };
type Feed = {
  total: number;
  unread_count: number;
  severity_totals: SeverityTotal[];
  items: FeedItem[];
};

async function authorize(page: Page, lang: string) {
  await page.addInitScript((code) => {
    window.localStorage.setItem('uzcure.lang', code as string);
  }, lang);
  const browser = page.context().browser();
  if (!browser) throw new Error('Playwright browser is unavailable');
  const storageState = await workspaceStorageState(browser, 'doctor', apiBase, process.env.NEXT_PUBLIC_BASE_PATH ?? '');
  await page.context().addCookies(storageState.cookies);
}

const isFeed = (response: Response) =>
  new URL(response.url()).pathname.replace(/^\/api/, '') === '/inbox/';

/** Every feed response seen so far, newest last. */
function feedRecorder(page: Page): { latest: () => Promise<Feed | undefined>; count: () => number } {
  const seen: Promise<Feed>[] = [];
  page.on('response', (response) => {
    if (isFeed(response)) seen.push(response.json() as Promise<Feed>);
  });
  return {
    latest: async () => (seen.length ? await seen[seen.length - 1] : undefined),
    count: () => seen.length,
  };
}

/** Click and return the feed response THAT CLICK caused — never a stale one. */
async function pressAndReadFeed(page: Page, click: Promise<void>): Promise<Feed> {
  const [response] = await Promise.all([page.waitForResponse(isFeed, { timeout: 20_000 }), click]);
  return (await response.json()) as Feed;
}

/** Severity printed on each card, in render order. */
async function renderedSeverities(page: Page): Promise<string[]> {
  return page.locator('[data-alert-row]').evaluateAll((cards) =>
    cards.map((card) => {
      const eyebrow = card.querySelector('[data-alert-kind]');
      const parts = (eyebrow?.textContent ?? '').split('|').map((p) => p.trim());
      return parts[1] ?? '';
    }),
  );
}

/** The severity encoded on the card edge, which drives the coloured border. */
async function cardSeverityAttributes(page: Page): Promise<string[]> {
  return page
    .locator('[data-alert-row]')
    .evaluateAll((cards) => cards.map((card) => card.getAttribute('data-severity') ?? ''));
}

test.describe('doctor inbox severity truth', () => {
  test('every card prints the severity the server sent for that row', async ({ page }) => {
    test.setTimeout(120_000);
    await authorize(page, 'en');
    const feeds = feedRecorder(page);
    await page.goto('/dashboard/inbox?view=alerts', { waitUntil: 'domcontentloaded' });
    await expect(page.locator('[data-alert-row]').first()).toBeVisible({ timeout: 20_000 });
    await expect(page.locator('[aria-busy="true"]')).toHaveCount(0, { timeout: 15_000 });

    const feed = await feeds.latest();
    expect(feed, 'the inbox feed response was captured').toBeTruthy();
    if (!feed) return;
    const painted = await renderedSeverities(page);
    const edges = await cardSeverityAttributes(page);

    expect(painted.length, 'one card per row the server returned').toBe(feed.items.length);
    for (let i = 0; i < feed.items.length; i += 1) {
      const row = feed.items[i];
      expect(
        painted[i],
        `card ${i} (${row.item_id}) must print the severity the API sent for that row`,
      ).toBe(expectedSeverityLabel(row.severity, 'en'));
      expect(
        edges[i],
        `card ${i} (${row.item_id}) must carry the server severity on its edge`,
      ).toBe(String(row.severity ?? '').toLowerCase());
    }
  });

  /**
   * THE BARRIER. Fails on 432dda3a: the chip counts unread items while the
   * list it filters is `status_filter=all`.
   */
  test('every severity chip states the count of the rows it actually selects', async ({ page }) => {
    test.setTimeout(180_000);
    await authorize(page, 'en');
    const feeds = feedRecorder(page);
    await page.goto('/dashboard/inbox?view=alerts', { waitUntil: 'domcontentloaded' });
    await expect(page.locator('[data-alert-row]').first()).toBeVisible({ timeout: 20_000 });
    await expect(page.locator('[aria-busy="true"]')).toHaveCount(0, { timeout: 15_000 });
    const opening = await feeds.latest();
    expect(opening, 'the inbox feed response was captured').toBeTruthy();
    if (!opening) return;

    const strip = page.locator('[data-severity-filter] [aria-pressed]');
    const labels = await strip.allInnerTexts();
    // Chip 0 is "All"; the rest are severities.
    const severityChips = labels.slice(1);
    expect(severityChips.length, 'the inbox under test has at least one severity chip').toBeGreaterThan(0);

    // The strip is the feed's own census, in the server's clinical order — not
    // a census of some other population, and not re-ordered in the browser.
    expect(
      await strip.evaluateAll((buttons) =>
        buttons.slice(1).map((b) => b.getAttribute('data-severity') ?? ''),
      ),
      'one chip per severity the feed reported, in the order the server gave',
    ).toEqual(opening.severity_totals.map((row) => row.severity));
    for (let i = 0; i < opening.severity_totals.length; i += 1) {
      const row = opening.severity_totals[i];
      expect(
        severityChips[i],
        `chip ${i} names the severity and states the count the server gave for it`,
      ).toContain(expectedSeverityLabel(row.severity, 'en'));
      expect(severityChips[i]).toContain(String(row.total));
    }

    for (let index = 0; index < severityChips.length; index += 1) {
      const label = severityChips[index];
      const stated = Number((label.match(/(\d+)/) ?? [])[1]);
      expect(Number.isFinite(stated), `chip "${label}" states a number`).toBe(true);

      const chip = strip.nth(index + 1);
      const feed = await pressAndReadFeed(page, chip.click());
      await expect(page.locator('[aria-busy="true"]')).toHaveCount(0, { timeout: 15_000 });

      expect(
        feed.total,
        `the chip "${label}" states ${stated}; the server answered ${feed.total} for the request that press issued`,
      ).toBe(stated);

      // And what is painted agrees with that same answer.
      const painted = await renderedSeverities(page);
      expect(
        painted.length,
        `"${label}" states ${stated} and the screen paints ${painted.length} cards`,
      ).toBe(Math.min(stated, feed.items.length));

      // Press again to clear, so the next chip starts from the full list.
      await pressAndReadFeed(page, chip.click());
      await expect(page.locator('[aria-busy="true"]')).toHaveCount(0, { timeout: 15_000 });
    }
  });

  /**
   * Defect 13 — one vocabulary for the card's handling state. The three words
   * answer one question about one pair of server facts (is_resolved, is_read),
   * so they must come from one register; "Review required" asserted an
   * obligation the /inbox/ contract never states.
   */
  test('the card status word comes from one vocabulary keyed on the server facts', async ({ page }) => {
    test.setTimeout(120_000);
    await authorize(page, 'en');
    const feeds = feedRecorder(page);
    await page.goto('/dashboard/inbox?view=alerts', { waitUntil: 'domcontentloaded' });
    await expect(page.locator('[data-alert-row]').first()).toBeVisible({ timeout: 20_000 });
    await expect(page.locator('[aria-busy="true"]')).toHaveCount(0, { timeout: 15_000 });
    const feed = await feeds.latest();
    expect(feed, 'the inbox feed response was captured').toBeTruthy();
    if (!feed) return;

    const statuses = await page
      .locator('[data-alert-row] [data-alert-handling]')
      .evaluateAll((nodes) => nodes.map((n) => (n.textContent ?? '').trim()));
    expect(statuses.length).toBe(feed.items.length);

    const messages = CORPUS.en;
    const word = (row: FeedItem) =>
      row.is_resolved
        ? messages.inboxHandlingResolved
        : row.is_read
          ? messages.inboxHandlingRead
          : messages.inboxHandlingUnread;

    for (let i = 0; i < feed.items.length; i += 1) {
      expect(statuses[i], `card ${i} (${feed.items[i].item_id}) status word`).toBe(word(feed.items[i]));
    }
  });
});
