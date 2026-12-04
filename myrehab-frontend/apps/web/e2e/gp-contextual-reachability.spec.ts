import { expect, test, type Page } from '@playwright/test';

/**
 * NAV-103 / TEST-004 / F08: the four GP manifest routes with no sidebar entry are reached
 * by clicking, not by typing a URL.
 *
 * Reproduced on the local stack (GP +998901234505) before this change:
 *   - sidebar: Today, Territorial patients, Patients, Alerts, Settings — no link to
 *     gp-newly-enrolled, gp-returning-home, gp-follow-ups or gp-care-plans;
 *   - the only in-app link to any of them was "Needs acknowledgement", rendered inside
 *     gp-today's EMPTY state, i.e. never while the GP has a caseload;
 *   - gp-newly-enrolled and gp-follow-ups said "No active territorial assignments … no
 *     current patient assignments authorised for this account" while Territorial patients
 *     listed the same GP's active assignment.
 *
 * Every step starts from a visible control and asserts destination URL AND rendered heading
 * (semantic readiness, TEST-003), browser back/forward and reload. Boundary-mocked (Layer B)
 * with the local API payloads.
 */
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const locales = [
  {
    code: 'en', nav: 'Workspace navigation', queues: 'Territorial queues', back: 'Back to territorial patients', queueEmpty: 'Nobody in this queue.', noAssignments: 'No active territorial assignments',
    links: { population: 'Territorial patients', acknowledgement: 'Needs acknowledgement', handover: 'Hospital to home', followUp: 'Follow-up', carePlans: 'Approved continuity plans' },
    titles: { population: 'Territorial patients', acknowledgement: 'New assignments awaiting acknowledgement', handover: 'Hospital-to-home handovers', followUp: 'Community follow-up', carePlans: 'Approved continuity plans' },
  },
  {
    code: 'ru', nav: 'Навигация по рабочему пространству', queues: 'Территориальные очереди', back: 'Назад к территориальным пациентам', queueEmpty: 'В этой очереди никого нет.', noAssignments: 'Нет активных территориальных прикреплений',
    links: { population: 'Территориальные пациенты', acknowledgement: 'Требует подтверждения', handover: 'Из больницы домой', followUp: 'Наблюдение', carePlans: 'Утверждённые планы непрерывного ухода' },
    titles: { population: 'Территориальные пациенты', acknowledgement: 'Новые назначения, ожидающие подтверждения', handover: 'Передача из больницы домой', followUp: 'Наблюдение по месту жительства', carePlans: 'Утверждённые планы непрерывного ухода' },
  },
  {
    code: 'uz', nav: 'Ish maydoni navigatsiyasi', queues: 'Hududiy navbatlar', back: 'Hududiy bemorlarga qaytish', queueEmpty: 'Bu navbatda hech kim yoʻq.', noAssignments: 'Faol hududiy biriktiruvlar yoʻq',
    links: { population: 'Hududiy bemorlar', acknowledgement: 'Tasdiqlash kerak', handover: 'Shifoxonadan uyga', followUp: 'Kuzatuv', carePlans: 'Tasdiqlangan davomiy parvarish rejalari' },
    titles: { population: 'Hududiy bemorlar', acknowledgement: 'Tasdiqlashni kutayotgan yangi biriktiruvlar', handover: 'Shifoxonadan uyga topshirishlar', followUp: 'Hududiy kuzatuv', carePlans: 'Tasdiqlangan davomiy parvarish rejalari' },
  },
  {
    code: 'uz-Cyrl', nav: 'Иш майдони навигацияси', queues: 'Ҳудудий навбатлар', back: 'Ҳудудий беморларга қайтиш', queueEmpty: 'Бу навбатда ҳеч ким йўқ.', noAssignments: 'Фаол ҳудудий бириктирувлар йўқ',
    links: { population: 'Ҳудудий беморлар', acknowledgement: 'Тасдиқлаш керак', handover: 'Шифохонадан уйга', followUp: 'Кузатув', carePlans: 'Тасдиқланган давомий парвариш режалари' },
    titles: { population: 'Ҳудудий беморлар', acknowledgement: 'Тасдиқлашни кутаётган янги бириктирувлар', handover: 'Шифохонадан уйга топширишлар', followUp: 'Ҳудудий кузатув', carePlans: 'Тасдиқланган давомий парвариш режалари' },
  },
] as const;

const handoverItem = {
  assignment_id: 1, patient_id: 1, patient_name: 'O3 Shahnoza Ergasheva-Mirzaahmedova', handover_state: 'treatment_center', queue: 'handover',
  acknowledged_at: null, first_contact_at: null,
  territory: { id: 1, code: 'o3_demo', name: 'O3 Demonstration territory' }, organization: { id: 1, code: 'o3_fp', name: 'O3 Demonstration family practice' }, access_basis: 'named_holder',
};

async function mockGp(page: Page, language: string) {
  await page.addInitScript((code) => localStorage.setItem('myrehab_lang', code), language);
  await page.route('**/api/auth/session-context', (route) => route.fulfill({ json: { role: 'gp', full_name: 'O3 GP', current_clinic_slug: 'main', authenticated: true } }));
  const list = (items: unknown[]) => ({ items, summary: { total: items.length } });
  await page.route('**/api/territory/today', (route) => route.fulfill({ json: list([handoverItem]) }));
  await page.route('**/api/territory/patients', (route) => route.fulfill({ json: list([handoverItem]) }));
  await page.route('**/api/territory/queues/handover', (route) => route.fulfill({ json: list([handoverItem]) }));
  await page.route('**/api/territory/queues/acknowledgement', (route) => route.fulfill({ json: list([]) }));
  await page.route('**/api/territory/queues/follow_up', (route) => route.fulfill({ json: list([]) }));
  await page.route('**/api/territory/care-plans', (route) => route.fulfill({ json: list([]) }));
  // Hospital-to-home also reads the practice's handover inbox; unmocked it would answer 401 to this
  // cookie-less context and the shell would (correctly) show the signed-out state.
  await page.route('**/api/care-transitions/inbox/**', (route) => route.fulfill({ json: { org_id: 1, total: 0, packets: [] } }));
}

for (const locale of locales) {
  test(`GP reaches every contextual territorial route by clicking, and back (${locale.code})`, async ({ page }) => {
    await mockGp(page, locale.code);
    const heading = page.getByRole('heading', { level: 1 });
    const atPopulation = async () => {
      await expect(page).toHaveURL(/\/dashboard\/gp-population$/);
      await expect(heading).toHaveText(locale.titles.population);
    };
    await page.goto(`${basePath}/dashboard/gp-today`, { waitUntil: 'domcontentloaded' });

    // Today already offers the queues while the caseload is non-empty.
    await expect(page.getByRole('navigation', { name: locale.queues })).toBeVisible();

    // Visible start control: the sidebar entry.
    await page.getByRole('navigation', { name: locale.nav }).first().getByRole('link', { name: locale.links.population }).click();
    await atPopulation();
    const queues = page.getByRole('navigation', { name: locale.queues });

    const steps = [
      { link: locale.links.acknowledgement, title: locale.titles.acknowledgement, path: 'gp-newly-enrolled', empty: true },
      { link: locale.links.handover, title: locale.titles.handover, path: 'gp-returning-home', empty: false },
      { link: locale.links.followUp, title: locale.titles.followUp, path: 'gp-follow-ups', empty: true },
      { link: locale.links.carePlans, title: locale.titles.carePlans, path: 'gp-care-plans', empty: null },
    ] as const;
    for (const step of steps) {
      const atDestination = async () => {
        await expect(page).toHaveURL(new RegExp(`/dashboard/${step.path}$`));
        await expect(heading).toHaveText(step.title);
      };
      await queues.getByRole('link', { name: step.link, exact: true }).click();
      await atDestination();
      if (step.empty === true) {
        await expect(page.getByRole('heading', { level: 2, name: locale.queueEmpty })).toBeVisible();
        await expect(page.getByRole('heading', { name: locale.noAssignments })).toHaveCount(0);
      } else if (step.empty === false) {
        await expect(page.getByText('O3 Shahnoza Ergasheva-Mirzaahmedova')).toBeVisible();
      }
      // Browser back returns to the population view; forward returns to the destination.
      await page.goBack({ waitUntil: 'domcontentloaded' });
      await atPopulation();
      await page.goForward({ waitUntil: 'domcontentloaded' });
      await atDestination();
      // Reload keeps the destination. (Back pressed on a freshly reloaded entry can leave URL and
      // page out of step in this Next build on any route — a shared router defect filed with its
      // own probe in coord/requests/opus5-o3-back-after-reload-desync.md — so it is not asserted
      // here; this spec proves the GP entry paths.)
      await page.reload({ waitUntil: 'domcontentloaded' });
      await atDestination();
      // The in-page back control leads to Territorial patients.
      await page.getByRole('link', { name: locale.back }).click();
      await atPopulation();
      await expect(queues).toBeVisible();
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  });
}
