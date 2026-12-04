/* Native PDFs preserve clinical identity, prescriptions and safety while
 * interactive screen controls are absent in all four locales. */
import { expect, test } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { statSync } from 'node:fs';
import { mockRehabApi, PLAN_JOB, PLAN_RESULT } from './fixtures/rehab-generation';
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const expectations = {
  en: ['Stop if pain exceeds', 'Contraindications by exercise', 'Draft'],
  ru: ['Прекратить при боли выше', 'Противопоказания по упражнениям', 'Черновик'],
  uz: ['Ogʻriq', 'Mashqlar boʻyicha qarshi koʻrsatmalar', 'Qoralama'],
  'uz-Cyrl': ['Оғриқ', 'Машқлар бўйича қарши кўрсатмалар', 'Қоралама'],
} as const;
type Printed = { bodiesHidden: number; controls: number; decision: number; outline: number; attention: number; lifecycle: number; rows: number; text: string };
type PrintProbe = { events: string[]; printed: Printed | null };
declare global { interface Window { __homePrintProbe: PrintProbe } }
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl'] as const) {
  test(`the native PDF in ${lang} preserves the whole noninteractive home programme`, async ({ page }, testInfo) => {
    await page.addInitScript(value => localStorage.setItem('myrehab_lang', value), lang);
    await mockRehabApi(page);
    await page.goto(`${basePath}/dashboard/composer?job_id=${PLAN_JOB}`);
    await page.getByTestId('plan-workspace').waitFor({ state: 'visible' });
    const disclosure = () => page.locator('[data-section-toggle]').evaluateAll(elements =>
      elements.map(element => [element.getAttribute('data-section-toggle'), element.getAttribute('aria-expanded')]));
    const before = await disclosure();
    await page.evaluate(() => {
      const probe: PrintProbe = { events: [], printed: null };
      window.__homePrintProbe = probe;
      window.addEventListener('beforeprint', () => {
        probe.events.push('beforeprint');
        const visible = (selector: string) => [...document.querySelectorAll<HTMLElement>(selector)].filter(element =>
          getComputedStyle(element).display !== 'none' && element.getBoundingClientRect().height > 0).length;
        probe.printed = {
          bodiesHidden: [...document.querySelectorAll<HTMLElement>('[data-section-body]')].filter(element => getComputedStyle(element).display === 'none').length,
          controls: visible('button, input, textarea, select'), decision: visible('#plan-decision, [data-plan-decision-bar]'),
          outline: visible('[data-plan-nav-strip]'), attention: visible('#plan-attention'), lifecycle: visible('[data-plan-decision-bar]'),
          rows: document.querySelectorAll('[data-exercise-row]').length, text: document.body.innerText,
        };
      });
      window.addEventListener('afterprint', () => probe.events.push('afterprint'));
    });
    await page.emulateMedia({ media: 'print' });
    // CSS-only emulation does not run the owner that mounts lazy sections.
    expect(await page.locator('[data-section-body]').evaluateAll(elements => elements.filter(element =>
      getComputedStyle(element).display === 'none' && element.childElementCount === 0).length)).toBeGreaterThan(0);
    expect(await page.evaluate(() => window.__homePrintProbe.events)).toEqual([]);
    const pdf = testInfo.outputPath(`home-programme-${lang}.pdf`);
    await page.pdf({ path: pdf, format: 'A4', printBackground: true });
    const probe = await page.evaluate(() => window.__homePrintProbe);
    expect(probe.events).toEqual(['beforeprint', 'afterprint']);
    expect(probe.printed).toMatchObject({ bodiesHidden: 0, controls: 0, decision: 0, outline: 0, attention: 0, lifecycle: 0, rows: 5 });
    const pdfText = execFileSync(process.env.UZCURE_PDF_PYTHON ?? 'python', ['-X', 'utf8', '-c',
      'import sys,pymupdf; d=pymupdf.open(sys.argv[1]); print("\\n".join(p.get_text() for p in d))', pdf], { encoding: 'utf8' });
    const normalize = (value: string) => value.toLocaleLowerCase(lang).replace(/\s+/g, ' ');
    const clinicalText = [...PLAN_RESULT.phases.flatMap(phase => [phase.phase_name, ...phase.exercises.map(exercise => exercise.name)]),
      'Documented near-fall on day 12', ...expectations[lang]];
    for (const text of clinicalText) {
      expect(normalize(probe.printed?.text ?? ''), 'native print DOM preserves supplied clinical text').toContain(normalize(text));
      expect(normalize(pdfText), 'actual PDF preserves supplied clinical text').toContain(normalize(text));
    }
    expect(pdfText).toContain('3 × 8');
    expect(pdfText).toContain('4/10');
    expect(pdfText).toContain('Twice daily');
    expect(pdfText).not.toMatch(/Plan amended|План изменён|Reja oʻzgartirildi|Режа ўзгартирилди/);
    expect(statSync(pdf).size).toBeGreaterThan(30_000);
    await testInfo.attach('home-programme-pdf', { path: pdf, contentType: 'application/pdf' });
    await testInfo.attach('home-programme-text', { body: pdfText, contentType: 'text/plain' });
    await page.emulateMedia({ media: 'screen' });
    await expect.poll(disclosure, { message: 'native printing restores screen disclosure state' }).toEqual(before);
  });
}
