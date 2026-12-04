import { expect, test } from '@playwright/test';

/**
 * Every GP and caregiver route names itself in the reader's language.
 *
 * Measured on the local stack in Chrome (ru/uz/uz-Cyrl, 1366×768) before this change, the
 * page heading stayed English on eight routes whose WorkspaceShell had only `title=`:
 * "My population", "Returning home", "Follow-ups", "Care plans", "Clinical alerts",
 * "Patients", "Caregiver reminders", "Caregiver care circle"
 * (evidence/opus-3/baseline/*-{ru,uz,uz-Cyrl}-1366x768.txt). The headings now also match
 * the sidebar/queue label that leads to them.
 */
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const routes = [
  { role: 'gp', path: 'gp-population', title: { en: 'Territorial patients', ru: 'Территориальные пациенты', uz: 'Hududiy bemorlar', 'uz-Cyrl': 'Ҳудудий беморлар' } },
  { role: 'gp', path: 'gp-returning-home', title: { en: 'Hospital-to-home handovers', ru: 'Передача из больницы домой', uz: 'Shifoxonadan uyga topshirishlar', 'uz-Cyrl': 'Шифохонадан уйга топширишлар' } },
  { role: 'gp', path: 'gp-follow-ups', title: { en: 'Community follow-up', ru: 'Наблюдение по месту жительства', uz: 'Hududiy kuzatuv', 'uz-Cyrl': 'Ҳудудий кузатув' } },
  { role: 'gp', path: 'gp-care-plans', title: { en: 'Approved continuity plans', ru: 'Утверждённые планы непрерывного ухода', uz: 'Tasdiqlangan davomiy parvarish rejalari', 'uz-Cyrl': 'Тасдиқланган давомий парвариш режалари' } },
  { role: 'gp', path: 'gp-alerts', title: { en: 'Clinical alerts', ru: 'Клинические предупреждения', uz: 'Klinik ogohlantirishlar', 'uz-Cyrl': 'Клиник огоҳлантиришлар' } },
  { role: 'gp', path: 'gp-patients', title: { en: 'Patients', ru: 'Пациенты', uz: 'Bemorlar', 'uz-Cyrl': 'Беморлар' } },
  { role: 'caregiver', path: 'caregiver-reminders', title: { en: 'Reminders', ru: 'Напоминания', uz: 'Eslatmalar', 'uz-Cyrl': 'Эслатмалар' } },
  { role: 'caregiver', path: 'caregiver-today', title: { en: "Today's care", ru: 'Сегодняшний уход', uz: 'Bugungi parvarish', 'uz-Cyrl': 'Бугунги парвариш' } },
] as const;

for (const code of ['en', 'ru', 'uz', 'uz-Cyrl'] as const) {
  test(`GP and caregiver route headings are localized (${code})`, async ({ page }) => {
    await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), code);
    let role = 'gp';
    await page.route('**/api/auth/session-context', (route) => route.fulfill({ json: { role, full_name: 'O3', current_clinic_slug: 'main', authenticated: true } }));
    // Data endpoints answer empty; the heading is the subject here.
    await page.route('**/api/territory/**', (route) => route.fulfill({ json: { items: [], summary: { total: 0 } } }));
    await page.route('**/api/caregivers/**', (route) => route.fulfill({ json: route.request().url().includes('/dashboard') ? { patients: [], alerts: null } : { alerts: [], total: 0 } }));
    for (const entry of routes) {
      role = entry.role;
      await page.goto(`${basePath}/dashboard/${entry.path}`, { waitUntil: 'domcontentloaded' });
      await expect(page.locator('html')).toHaveAttribute('lang', code);
      const heading = page.getByRole('heading', { level: 1 });
      const expected: string = entry.title[code];
      await expect(heading).toHaveText(expected);
      if (code !== 'en') await expect(heading).not.toHaveText(entry.title.en);
    }
  });
}
