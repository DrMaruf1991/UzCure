import { expect, test, type Page } from '@playwright/test';
import { mockRehabApi } from './fixtures/rehab-generation';
import uzNotReady from './fixtures/job-records/c28/uz-draft-incomplete-not-ready-1a956aa8.json';
import enDraft from './fixtures/job-records/c28/en-draft-incomplete-853398da.json';
import ruStopped from './fixtures/job-records/c28/ru-stopped-technical-c7c1decf.json';
import uzCyrlStopped from './fixtures/job-records/c28/uz-cyrl-stopped-technical-522998e0.json';
import { PRESENTATION_STATE_COPY, REFUSAL_DETAIL_COPY } from '../src/lib/plan-refusal-copy';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import uzCyrl from '../src/locales/uz-Cyrl.json';

/* THE FOUR CANDIDATE-28 JOBS AS THE DOCTOR READ THEM (Astra, staging 2026-10-17,
 * artifacts/claude-four-cases-c28/ASTRA-C28-SCREENS.md). The records the staging
 * API returned (job-*.full.json, the default read of each job) are served here
 * unchanged, patient id aside (the fixture roster's 42): the uz draft whose
 * every presentation is UNVERIFIED (its one decision and 33 findings), the en
 * draft with four READY presentations and an empty medication schedule beside
 * six case medicines, and the ru and uz-Cyrl drafts that stopped for a
 * technical reason with retryable:false. Each check below failed on the
 * deployed web build 809b2b22 and names the Astra finding it closes. Fixture
 * transport, no provider. */
test.describe.configure({ mode: 'parallel' });

const LOCALES = { en, ru, uz, 'uz-Cyrl': uzCyrl } as const;
type Lang = keyof typeof LOCALES;
const LANGS = Object.keys(LOCALES) as Lang[];
const word = (lang: Lang, key: string): string => (LOCALES[lang] as Record<string, string>)[key];
const tuple = (copy: readonly string[] | undefined, lang: Lang): string => copy?.[LANGS.indexOf(lang)] ?? '<missing>';

async function openJob(page: Page, lang: Lang, job: Record<string, unknown>, width = 1366, height = 768) {
  await page.setViewportSize({ width, height });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.addInitScript((code) => { localStorage.setItem('uzcure.lang', code); localStorage.setItem('myrehab_lang', code); }, lang);
  await mockRehabApi(page, { job });
  await page.goto(`/dashboard/composer?job_id=${job.job_id}`);
}

const countIn = (page: Page, selector: string, sentence: string) => page.locator(selector).first().evaluate((node, text) => {
  const haystack = node.textContent ?? '';
  let count = 0;
  for (let at = haystack.indexOf(text); at >= 0; at = haystack.indexOf(text, at + text.length)) count++;
  return count;
}, sentence);

/* The safety bar is a collapsed <details>; open it as the rail's blocker does, once it is mounted. */
async function openSafetyBar(page: Page) {
  await page.locator('#plan-safety-bar').waitFor({ state: 'attached' });
  await page.evaluate(() => { const bar = document.getElementById('plan-safety-bar') as HTMLDetailsElement | null; if (bar) bar.open = true; });
}
const condition = async (page: Page, attribute: string) => JSON.parse((await page.getByTestId('plan-workspace').getAttribute(attribute)) ?? 'null');

type Finding = { finding_id: string; code: string; detail: string; subject: string };
const uzFindings = uzNotReady.result.findings as Finding[];
const uzDecision = uzNotReady.review.decision_queue[0];

/* Staging 2026-10-29: at 1440px the not-ready view put the safety bar in the absent rail's 3fr column and
 * its summary broke letter by letter. The bar sits under the alert, as wide as it. */
test('the not-ready view keeps its safety bar in one column at 1440px', async ({ page }) => {
  await openJob(page, 'uz', uzNotReady, 1440, 1000);
  await expect(page.locator('#plan-safety-bar')).toBeVisible();
  const alert = (await page.locator('[data-plan-not-ready="uz"]').boundingBox())!;
  const bar = (await page.locator('#plan-safety-bar').boundingBox())!;
  expect(bar.y).toBeGreaterThanOrEqual(alert.y + alert.height);
  expect(bar.width).toBeGreaterThan(alert.width * 0.9);
});

for (const lang of LANGS) {
  test(`F1: a record whose presentation is not ready still reaches its review record in ${lang}`, async ({ page }) => {
    await openJob(page, lang, uzNotReady, 1920, 1080);
    // the presentation state stays truthful: no plan body, the not-ready statement
    const workspace = page.locator('[data-plan-presentation-state="not-ready"]');
    await expect(workspace).toBeVisible();
    await expect(page.locator('[data-plan-not-ready="uz"]')).toHaveCount(1);
    await expect(page.locator('[data-plan-nav="phases"]')).toHaveCount(0);
    await expect(page.locator('#phases')).toHaveCount(0);
    // the server's one decision is on this screen, as its own record, with its findings
    await expect(page.locator('#plan-review-queue')).toHaveCount(1);
    await expect(page.locator(`[data-review-task="${uzDecision.id}"]`)).toHaveCount(1);
    await openSafetyBar(page);
    await expect(page.locator('#plan-review-queue')).toBeVisible();
    for (const id of uzDecision.finding_ids) {
      const detail = uzFindings.find((row) => row.finding_id === id)!.detail;
      expect(await countIn(page, '[data-plan-workstation]', detail), id).toBe(1);
    }
    // every other finding is read among the notes: the screen's own measure says none is lost
    await expect(page.locator('[data-review-notes]')).toHaveCount(1);
    await expect.poll(async () => (await condition(page, 'data-plan-condition'))?.fields?.findings ?? null).toEqual([46, 46]);
    await expect.poll(async () => (await condition(page, 'data-review-condition'))?.lost ?? null).toEqual([]);
    await expect.poll(() => page.getByTestId('plan-workspace').getAttribute('data-review-lost')).toBe('0');
  });

  test(`F1: the decision bar's "decide the findings" blocker leads to the decision in ${lang}`, async ({ page }) => {
    await openJob(page, lang, uzNotReady, 1366, 768);
    const blocker = page.locator('[data-plan-bar-blocker]');
    await expect(blocker).toBeVisible();
    await expect(blocker).toHaveAttribute('href', '#plan-review-queue');
    await blocker.click();
    await expect(page.locator('#plan-safety-bar')).toHaveAttribute('open', '');
    await expect(page.locator(`[data-review-task="${uzDecision.id}"]`)).toBeVisible();
  });

  test(`F3: the medicines section says what the record says, never a fixed sentence beside it, in ${lang}`, async ({ page }) => {
    await openJob(page, lang, enDraft, 1920, 1080);
    await expect(page.locator('[data-plan-layout="document"]')).toBeVisible();
    // the case's medicines are listed; the record's own reason for the empty schedule sits with them, once
    await expect(page.locator('[data-med-missing]')).toHaveCount(1);
    const omission = (enDraft.result.omitted_sections as Array<{ section: string; reason: string; section_keys: string[] }>).find((row) => row.section_keys.includes('medication_schedule'))!;
    await expect(page.locator('#meds [data-omitted-section]')).toHaveCount(1);
    await expect(page.locator('#meds [data-omitted-section]')).toContainText(omission.reason);
    expect(await countIn(page, '[data-plan-workstation]', omission.reason)).toBe(1);
    expect(await countIn(page, '[data-plan-workstation]', omission.section)).toBe(1);
    // the omission of a section the plan does not draw stays in "Not covered by this plan"
    await expect(page.locator('[data-plan-not-covered] [data-omitted-section]')).toHaveCount(1);
    await expect(page.locator('[data-plan-not-covered] [data-omitted-section]')).toContainText('Diet');
    // the fixed line is not printed under six medicines
    expect(await countIn(page, '[data-plan-workstation]', word(lang, 'planMedEmpty'))).toBe(0);
    await expect(page.locator('[data-section-empty="meds"]')).toHaveCount(0);
    await openSafetyBar(page);
    await expect.poll(async () => (await condition(page, 'data-plan-condition'))?.fields?.omitted_sections ?? null).toEqual([3, 3]);
  });

  test(`F2: a blocker path names the exercise field in ${lang}`, async ({ page }) => {
    await openJob(page, lang, enDraft, 1366, 768);
    const blockers = page.locator('[data-approve-blockers]');
    await expect(blockers).toHaveCount(1);
    await expect(blockers).toContainText(word(lang, 'planDoseDaysLabel'));
    await expect(blockers).not.toContainText(tuple(REFUSAL_DETAIL_COPY.unknownField, lang));
  });

  test(`F7: the rail says a language version's state in words in ${lang}`, async ({ page }) => {
    await openJob(page, lang, enDraft, 1366, 768);
    const state = page.locator('[data-rail-language="en"] [data-rail-language-state-label]');
    await expect(state).toHaveCount(1);
    await expect(state).toHaveText(': ' + tuple((PRESENTATION_STATE_COPY as Record<string, readonly string[]>).READY, lang));
    await expect(state).not.toHaveText(': READY');
  });
}

test('F3: a record that truly holds no medicine says so in the locale sentence', async ({ page }) => {
  const facts = enDraft.result.case_facts as Array<Record<string, unknown>>;
  const omissions = enDraft.result.omitted_sections as Array<{ section_keys: string[] }>;
  const withoutMedicines = {
    ...structuredClone(enDraft),
    result: {
      ...structuredClone(enDraft.result),
      case_facts: facts.filter((fact) => (fact.assessment_annotations as { category?: string } | undefined)?.category !== 'medication'),
      omitted_sections: omissions.filter((row) => !row.section_keys.includes('medication_schedule')),
    },
  };
  await openJob(page, 'en', withoutMedicines, 1920, 1080);
  await expect(page.locator('[data-plan-layout="document"]')).toBeVisible();
  await expect(page.locator('[data-med-missing]')).toHaveCount(0);
  await expect(page.locator('#meds [data-omitted-section]')).toHaveCount(0);
  await expect(page.locator('[data-section-empty="meds"]')).toHaveCount(1);
  await expect(page.locator('[data-section-empty="meds"]')).toHaveText(word('en', 'planMedEmpty'));
});

for (const [lang, job, name] of [['en', enDraft, 'en'], ['ru', ruStopped, 'ru'], ['uz-Cyrl', uzCyrlStopped, 'uz-Cyrl']] as const) {
  test(`F4: the review meter counts only what the task row does not print (${name} job, ${lang})`, async ({ page }) => {
    await openJob(page, lang, job, 1920, 1080);
    await openSafetyBar(page);
    await expect(page.locator('#plan-review-queue')).toBeVisible();
    // the rail prints severity and blocking for the same tasks; the meter must not count them lost
    await expect.poll(async () => (await condition(page, 'data-review-condition'))?.lost ?? null).toEqual([]);
    await expect.poll(() => page.getByTestId('plan-workspace').getAttribute('data-review-lost')).toBe('0');
  });
}

for (const [lang, job] of [['ru', ruStopped], ['en', ruStopped], ['uz-Cyrl', uzCyrlStopped], ['uz', uzCyrlStopped]] as const) {
  test(`F10: a technical stop the record marks retryable:false does not invite a new generation in ${lang}`, async ({ page }) => {
    expect(job.retryable).toBe(false);
    await openJob(page, lang, job, 1366, 768);
    const notice = page.locator('[data-plan-technical-stop]');
    await expect(notice).toBeVisible();
    await expect(notice).toContainText(word(lang, 'prog.state.draftTechnicalStopBodyNotRetryable'));
    await expect(notice).not.toContainText(word(lang, 'prog.state.draftTechnicalStopBody'));
  });
}

for (const lang of ['ru', 'uz', 'uz-Cyrl'] as const) {
  test(`F8: the exercise editor's notes label is certified in ${lang}`, async ({ page }) => {
    await openJob(page, lang, enDraft, 1920, 1080);
    await expect(page.locator('[data-plan-layout="document"]')).toBeVisible();
    await page.locator('[data-exercise-menu]').first().click();
    await page.getByRole('menuitem', { name: word(lang, 'planEditExercise') }).click();
    // the notes field's own caption (the label's span, not the field's text, which the
    // label's text content also carries) is the certified word in the interface language
    const notes = page.locator('textarea[name="notes"]');
    await expect(notes).toHaveCount(1);
    // the control's own associated label (HTMLTextAreaElement.labels), its caption read without the field's text
    expect(await notes.evaluate((el) => {
      const label = (el as HTMLTextAreaElement).labels?.[0];
      return Array.from(label?.childNodes ?? []).filter((node) => node !== el).map((node) => node.textContent ?? '').join('').trim();
    })).toBe(word(lang, 'planExNotes'));
    const missing = await page.evaluate(() => (window as unknown as { __uzcureMissingTranslations?: Record<string, string[]> }).__uzcureMissingTranslations?.[document.documentElement.lang] ?? []);
    expect(missing).toEqual([]);
  });
}
