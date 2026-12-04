import { expect, test, type Page } from '@playwright/test';

import { PLAN_JOB, ROSTER, mockRehabApi } from './fixtures/rehab-generation';
import { API_GLOB, apiPath } from './support/local-api';

/* THE DOCTOR'S COMPOSER AND INBOX, IN ALL FOUR LANGUAGES, ON THE MOCKED API.
   This spec signed a real doctor in through /auth/workspace-access and read
   the live API. In the fixture run nothing listens on the API base, so every
   locale failed at the door ("Failed to fetch") before asserting anything.
   The contract it states — every label follows the interface language, the
   patient stays the authority, generation is never auto-submitted, nothing
   scrolls sideways — needs no live backend: the screens are driven by the
   same real-shaped payloads every other composer spec uses
   (fixtures/rehab-generation), intercepted by path (support/local-api). */
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const locales = [
  {
    code: 'en',
    title: 'Create a rehabilitation plan',
    removedEyebrow: 'New rehabilitation plan',
    patient: 'Patient',
    patientSearch: 'Search by patient name or ID',
    history: 'Case history',
    generate: 'Generate rehabilitation plan',
    inbox: 'Alerts and plans requiring review',
    queue: 'Plans awaiting physician review',
    review: 'Physician plan review'
  },
  {
    code: 'uz',
    title: 'Reabilitatsiya rejasini yaratish',
    removedEyebrow: 'Yangi reabilitatsiya rejasi',
    patient: 'Bemor',
    patientSearch: 'Bemor ismi yoki ID boʻyicha qidiring',
    history: 'Kasallik tarixi',
    generate: 'Reabilitatsiya rejasini yaratish',
    inbox: 'Koʻrib chiqilishi kerak boʻlgan ogohlantirishlar va rejalar',
    queue: 'Shifokor koʻrigini kutayotgan rejalar',
    review: 'Shifokor reja koʻrigi'
  },
  {
    code: 'ru',
    title: 'Создать план реабилитации',
    removedEyebrow: 'Новый план реабилитации',
    patient: 'Пациент',
    patientSearch: 'Поиск по имени пациента или ID',
    history: 'История болезни',
    generate: 'Создать план реабилитации',
    inbox: 'Оповещения и планы, требующие проверки',
    queue: 'Планы, ожидающие проверки врача',
    review: 'Врачебная проверка плана'
  },
  {
    code: 'uz-Cyrl',
    title: 'Реабилитация режасини яратиш',
    removedEyebrow: 'Янги реабилитация режаси',
    patient: 'Бемор',
    patientSearch: 'Бемор исми ёки ID бўйича қидиринг',
    history: 'Касаллик тарихи',
    generate: 'Реабилитация режасини яратиш',
    inbox: 'Кўриб чиқилиши керак бўлган огоҳлантиришлар ва режалар',
    queue: 'Шифокор кўригини кутаётган режалар',
    review: 'Шифокор режа кўриги'
  }
] as const;

/* At least 20 words: the case history is 20 to 900 words (a2d0b065). */
const CASE =
  'Post-operative rehabilitation case history with restrictions, goals, medication review, contraindications and functional assessment needs; day 12 after a total knee replacement, flexion 85 degrees, walking with one stick.';

/* The inbox beside the composer: its feed and census empty, the review queue
   holding the one produced plan the fixture's job record answers for. */
async function mockInbox(page: Page) {
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/inbox/summary') return json({ alerts: 0, notifications: 0, total: 0, scope: { role: 'doctor', clinic_id: 1 } });
    if (path === '/inbox/unread-count') return json({ unread_count: 0, unresolved_alert_count: 0, by_severity: {} });
    if (path === '/inbox/' && route.request().method() === 'GET')
      return json({ total: 0, unread_count: 0, unresolved_count: 0, page: 1, limit: 24, has_more: false, severity_totals: [], items: [] });
    if (path === '/messages/conversations') return json([]);
    if (path === '/mdt/teams/my') return json([]);
    return route.fallback();
  });
}

for (const locale of locales) {
  test(`doctor composer preserves patient authority and safety copy in ${locale.code}`, async ({ page }) => {
    await page.addInitScript((value) => {
      try {
        localStorage.setItem('myrehab_lang', value);
      } catch {
        /* storage unavailable — the choice still applies for this session */
      }
    }, locale.code);
    await mockRehabApi(page, {
      jobs: [{ job_id: PLAN_JOB, patient_id: ROSTER[0].patient_id, status: 'succeeded', verdict: 'proceed', created_at: '2026-09-05T09:00:00Z' }],
    });
    await mockInbox(page);
    const mutations: string[] = [];
    page.on('request', (request) => {
      if (request.method() === 'POST' && /\/plans\/jobs$/.test(request.url()))
        mutations.push(request.url());
    });
    await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('html')).toHaveAttribute('lang', locale.code);
    await page.locator('[data-screen="input"]').waitFor({ state: 'visible' });
    await expect(page.getByRole('heading', { name: locale.title })).toBeVisible();
    await expect(page.getByText(locale.removedEyebrow)).toHaveCount(0);
    /* The patient section, and its one field: the roster combobox, labelled
       by its search hint (the rebuilt intake, 8c863cd1). */
    await expect(page.getByRole('region', { name: locale.patient })).toBeVisible();
    const patient = page.getByRole('combobox', { name: locale.patientSearch });
    await patient.fill(String(ROSTER[0].patient_id));
    const history = page.getByRole('textbox', { name: locale.history, exact: true });
    await expect(history).toBeVisible();
    await expect(page.getByRole('button', { name: locale.generate })).toBeDisabled();
    await history.fill(CASE);
    // Asserted ENABLED and deliberately NOT clicked: this test's subject is
    // that the composer never auto-submits, and the `mutations` listener
    // proves no POST /plans/jobs was made once the inputs are complete.
    await expect(page.getByRole('button', { name: locale.generate })).toBeEnabled();
    await expect(page.locator('main a[href*="patient-chart?patient_id="]')).toHaveAttribute(
      'href',
      /patient-chart\?patient_id=\d+/
    );
    expect(mutations).toEqual([]);
    const overflow = await page.evaluate(() => ({
      clientWidth: document.documentElement.clientWidth,
      scrollWidth: document.documentElement.scrollWidth,
      offenders: [...document.querySelectorAll<HTMLElement>('body *')]
        .map((element) => ({
          tag: element.tagName,
          id: element.id,
          className: element.className,
          text: element.textContent?.trim().slice(0, 80),
          parent: element.parentElement?.className,
          left: element.getBoundingClientRect().left,
          right: element.getBoundingClientRect().right,
          width: element.getBoundingClientRect().width
        }))
        .filter((item) => item.right > document.documentElement.clientWidth + 1 || item.left < -1)
        .slice(0, 12)
    }));
    expect(overflow.scrollWidth, JSON.stringify(overflow)).toBeLessThanOrEqual(overflow.clientWidth);
    await page.goto(`${basePath}/dashboard/inbox?view=alerts`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { name: locale.inbox })).toBeVisible();
    await expect(page.getByRole('heading', { name: locale.queue })).toBeVisible();
    const reviewLink = page.locator('main a[href*="composer?job_id="]').first();
    await expect(reviewLink).toBeVisible();
    await reviewLink.click();
    await expect(page.getByText(locale.review, { exact: true }).first()).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute('lang', locale.code);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= document.documentElement.clientWidth
      )
    ).toBe(true);
    expect(mutations).toEqual([]);
  });
}
