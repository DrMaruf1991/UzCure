import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';
import { WORKSPACE_MENUS, credentialsFor, type RoleKey } from './support/workspace-menu';

/* LIVE reader-language sweep of the deployed STAGING web: the signed-out pages,
 * and every role the operator supplies credentials for.
 *
 * N2 (owner directive, Part N): "Which frontend components incorrectly display
 * English in other locales." The fixture sweep (four-language-sweep.spec.ts)
 * removes server data before it looks, so it cannot see the server's own
 * English prose on a translated screen - the class that patient-today.tsx had
 * (524aaa39). This sweep keeps it, and names the source of every hit:
 *   server:<api path>  the text came verbatim from an API answer on that page;
 *   chrome             the text is the web's own (a literal or a corpus gap).
 *
 * Untranslated, per UI language, in text whose nearest [lang] is the UI language
 * (text the page marks as another language - the plan body in the patient's
 * language - is the record's language, disclosed, and not counted):
 *   ru, uz-Cyrl  a Latin word of four letters or more outside a short list of
 *                product names, units and acronyms;
 *   uz           a word the English corpus uses and the Uzbek corpus never does.
 * Visible text nodes and the aria-label/title/placeholder/alt of visible elements.
 *
 * Read-only. One page at a time; the browser's API calls are spaced so a
 * single user never exceeds 12 requests per second (the production burst
 * limit is 20/s per user, then a 300 s block).
 *   PLAYWRIGHT_BASE_URL=https://staging.uzcure.com
 *   NEXT_PUBLIC_API_BASE_URL=https://api-staging.uzcure.com/api
 *   UZCURE_NETWORK_ALLOW=staging.uzcure.com,api-staging.uzcure.com
 *   UZCURE_TEST_<ROLE>_PHONE / _PASSWORD   (per signed-in role; e2e/support/workspace-menu.ts)
 *   SWEEP_OUT=/evidence/sweep   (JSON report per role)
 *   npx playwright test --project=large-desktop --workers=1 e2e/live-reader-language-sweep.spec.ts */
const LIVE = process.env.PLAYWRIGHT_BASE_URL ?? '';
const API = (process.env.NEXT_PUBLIC_API_BASE_URL ?? '').replace(/\/$/, '');
/* STAGING ONLY (owner, 2026-10-09: work and verify on staging, never preview).
   Staging has no demo account and none is invented: role "public" reads the
   signed-out pages; a named role signs in with the credentials the operator
   supplies (UZCURE_TEST_<ROLE>_PHONE / _PASSWORD) and is skipped, by name,
   without them. */
test.skip(!/^https:\/\/staging\.uzcure\.com\/?$/.test(LIVE) || API !== 'https://api-staging.uzcure.com/api',
  'LIVE staging only (PLAYWRIGHT_BASE_URL=https://staging.uzcure.com, NEXT_PUBLIC_API_BASE_URL=https://api-staging.uzcure.com/api)');
// Not serial: every role is swept even when another role's screens fail.

const ROLES = (process.env.SWEEP_ROLES ?? 'public,patient,caregiver,doctor,nurse,gp,clinic_admin,admin').split(',');
const LANGS = ['ru', 'uz', 'uz-Cyrl'] as const;
const MAX_PAGES = Number(process.env.SWEEP_MAX_PAGES ?? 16);
const OUT = process.env.SWEEP_OUT ?? '';

const corpus = (lang: string): Record<string, string> => JSON.parse(readFileSync(`src/locales/${lang}.json`, 'utf8'));
const words = (values: string[]) => new Set(values.flatMap(v => (v.toLowerCase().match(/[a-z]{4,}/g) ?? [])));
const enWords = words(Object.values(corpus('en')));
const uzWords = words(Object.values(corpus('uz')));
const EN_ONLY = [...enWords].filter(w => !uzWords.has(w));

type Hit = { page: string; lang: string; word: string; context: string; source: string; attr?: string; element?: string };

const isRole = (role: string): role is RoleKey => Object.hasOwn(WORKSPACE_MENUS, role);

/* The real password sign-in (POST /auth/login, as e2e/support/workspace-session.ts
   does), then the role's own landing page. */
async function signIn(page: Page, role: RoleKey, credentials: { phone: string; password: string }) {
  await page.goto('/login');
  const status = await page.evaluate(async ({ endpoint, phone, password }) => {
    const response = await fetch(`${endpoint}/auth/login`, { method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify({ phone, password }) });
    return response.status;
  }, { endpoint: API, ...credentials });
  expect(status, `${role}: credentialed sign-in`).toBe(200);
  await page.goto(WORKSPACE_MENUS[role].landing);
  await page.waitForURL(url => !url.pathname.startsWith('/login'), { timeout: 30_000 });
}

/* Space the browser's API requests: at most one every 85 ms per page (<= 12/s). */
async function paceApi(page: Page) {
  let next = 0;
  await page.route(/\/api\//, async route => {
    const now = Date.now();
    const at = Math.max(now, next);
    next = at + 85;
    if (at > now) await new Promise(resolve => setTimeout(resolve, at - now));
    await route.continue();
  });
}

function strings(value: unknown, out: string[]): void {
  if (typeof value === 'string') { if (value.trim()) out.push(value.trim()); }
  else if (Array.isArray(value)) value.forEach(item => strings(item, out));
  else if (value && typeof value === 'object') Object.values(value).forEach(item => strings(item, out));
}

for (const role of ROLES) {
  test(`${role}: no English or single-language server prose on ru, uz and uz-Cyrl screens`, async ({ page }) => {
    test.setTimeout(1_800_000);
    await paceApi(page);
    const served: Array<{ path: string; text: string }> = [];
    const answers: Array<{ at: number; status: number; path: string }> = [];
    page.on('response', async response => {
      const url = new URL(response.url());
      if (!url.pathname.startsWith('/api/')) return;
      answers.push({ at: Date.now(), status: response.status(), path: url.pathname });
      if (!(response.headers()['content-type'] ?? '').includes('json')) return;
      try { const all: string[] = []; strings(await response.json(), all); for (const text of all) served.push({ path: url.pathname, text }); } catch { /* body gone */ }
    });
    const signedOut = role === 'public';
    if (signedOut) await page.goto('/login');
    else {
      test.skip(!isRole(role), `unknown role ${role}`);
      const credentials = isRole(role) ? credentialsFor(role) : null;
      test.skip(!credentials, `${role}: no credentials in UZCURE_TEST_<ROLE>_PHONE/_PASSWORD; no demo account is invented`);
      await signIn(page, role as RoleKey, credentials!);
    }
    const landing = new URL(page.url()).pathname;
    await page.waitForLoadState('networkidle', { timeout: 20_000 }).catch(() => undefined);
    /* The role's own navigation decides the pages: wait for it to render before reading it. */
    await expect.poll(() => page.locator('a[href^="/dashboard/"]').count(), { timeout: 30_000 }).toBeGreaterThan(2).catch(() => undefined);
    const discovered = await page.locator('a[href^="/dashboard"]').evaluateAll(links => [...new Set(links.map(a => new URL((a as HTMLAnchorElement).href).pathname))]);
    const pages = signedOut ? ['/', '/login'] : [landing, ...discovered.filter(p => p !== landing)].slice(0, MAX_PAGES);
    console.log(`[${role}] pages ${JSON.stringify(pages)}`);
    const hits: Hit[] = [];
    const visited: Array<{ page: string; lang: string; htmlLang: string | null; status: string }> = [];
    for (const path of pages) {
      for (const lang of LANGS) {
        served.length = 0;
        await page.evaluate(l => localStorage.setItem('myrehab_lang', l), lang);
        try {
          await page.goto(path, { waitUntil: 'domcontentloaded' });
          await page.waitForLoadState('networkidle', { timeout: 20_000 }).catch(() => undefined);
          await page.locator('[aria-busy="true"]').first().waitFor({ state: 'detached', timeout: 15_000 }).catch(() => undefined);
          await page.waitForTimeout(600);
        } catch (error) {
          visited.push({ page: path, lang, htmlLang: null, status: `load failed: ${String(error).slice(0, 120)}` });
          continue;
        }
        const htmlLang = await page.locator('html').getAttribute('lang');
        const found = await page.evaluate(({ lang, enOnly }) => {
          const BRANDS = /\b(?:UzCure|MyHub|MyRehab|MDT|PubMed|PMID|DOI|HTTPS?|PDF|MP4|WebM|SpO2|RPE|Borg|mmHg|bpm|Telegram|Google|Chrome|Sentry|ICD|FHIR|LSVT|LOUD|COVID|BOSU|GMFCS)\b/g;
          const english = new Set(enOnly);
          const out: Array<{ word: string; context: string; attr?: string; element?: string }> = [];
          /* Where the hit is painted: tag, data-* attributes and the nearest data-* ancestor. */
          const describe = (el: Element) => {
            const own = (e: Element) => `${e.tagName.toLowerCase()}${[...e.attributes].filter(a => a.name.startsWith('data-') || a.name === 'role' || a.name === 'id').map(a => `[${a.name}${a.value ? `=${a.value.slice(0, 30)}` : ''}]`).join('')}`;
            let up: Element | null = el.parentElement;
            while (up && ![...up.attributes].some(a => a.name.startsWith('data-'))) up = up.parentElement;
            return `${own(el)}${up ? ` in ${own(up)}` : ''}`;
          };
          const visible = (el: Element | null) => {
            if (!el) return false;
            const style = getComputedStyle(el);
            if (style.visibility === 'hidden' || style.display === 'none') return false;
            const box = (el as HTMLElement).getBoundingClientRect();
            return box.width > 0 && box.height > 0;
          };
          const scan = (text: string, el: Element, attr?: string) => {
            const nearest = el.closest('[lang]')?.getAttribute('lang') ?? '';
            if (nearest && nearest.toLowerCase() !== lang.toLowerCase()) return;
            const clean = text.replace(BRANDS, ' ');
            const flagged = new Set<string>();
            if (lang !== 'uz') for (const w of clean.match(/[A-Za-z]{4,}/g) ?? []) flagged.add(w);
            for (const w of clean.toLowerCase().match(/[a-z]{4,}/g) ?? []) if (english.has(w)) flagged.add(w);
            for (const word of flagged) {
              const at = text.indexOf(word);
              out.push({ word, context: text.slice(Math.max(0, at - 50), at + word.length + 50).replace(/\s+/g, ' ').trim(), attr, element: describe(el) });
            }
          };
          const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            const parent = node.parentElement;
            if (!parent || ['SCRIPT', 'STYLE', 'NOSCRIPT', 'CODE'].includes(parent.tagName) || !visible(parent)) continue;
            const text = (node.textContent ?? '').trim();
            if (text) scan(text, parent);
          }
          for (const el of document.querySelectorAll('[aria-label],[title],[placeholder],img[alt]')) {
            if (!visible(el)) continue;
            for (const attr of ['aria-label', 'title', 'placeholder', 'alt']) {
              const value = el.getAttribute(attr);
              if (value) scan(value, el, attr);
            }
          }
          return out;
        }, { lang, enOnly: EN_ONLY });
        for (const hit of found) {
          const origin = served.find(item => item.text.includes(hit.context.length > 12 ? hit.context.slice(0, 40).trim() : hit.word) || (item.text.includes(hit.word) && hit.context.includes(item.text.slice(0, 30))));
          hits.push({ page: path, lang, ...hit, source: origin ? `server:${origin.path}` : 'chrome' });
        }
        visited.push({ page: path, lang, htmlLang, status: 'ok' });
        await page.waitForTimeout(1_200);
      }
    }
    const perSecond = new Map<number, number>();
    for (const answer of answers) perSecond.set(Math.floor(answer.at / 1000), (perSecond.get(Math.floor(answer.at / 1000)) ?? 0) + 1);
    const refused = answers.filter(answer => answer.status === 429 || answer.status >= 500);
    const unique = new Map<string, Hit & { langs: string[] }>();
    for (const hit of hits) {
      const key = `${hit.page}|${hit.word}|${hit.context}|${hit.source}`;
      const prior = unique.get(key);
      if (prior) prior.langs.push(hit.lang); else unique.set(key, { ...hit, langs: [hit.lang] });
    }
    const report = { role, landing, pages, visited, apiAnswers: answers.length, busiestSecond: Math.max(0, ...perSecond.values()), refused, hits: [...unique.values()] };
    if (OUT) { mkdirSync(OUT, { recursive: true }); writeFileSync(`${OUT}/${role}.json`, JSON.stringify(report, null, 1)); }
    console.log(`[${role}] visited ${visited.length}, api ${answers.length}, busiest ${report.busiestSecond}/s, refused ${refused.length}, hits ${report.hits.length} (server ${report.hits.filter(h => h.source !== 'chrome').length}, chrome ${report.hits.filter(h => h.source === 'chrome').length})`);
    for (const hit of report.hits.slice(0, 60)) console.log(`[${role}] ${hit.langs.join('+')} ${hit.page} ${hit.source}${hit.attr ? ` @${hit.attr}` : ''} <${hit.element}> "${hit.word}" :: ${hit.context}`);
    expect(refused, 'a blocked (429) or failed (5xx) API answer').toEqual([]);
    expect.soft(report.hits, `${role}: English or server prose on translated screens`).toEqual([]);
  });
}
