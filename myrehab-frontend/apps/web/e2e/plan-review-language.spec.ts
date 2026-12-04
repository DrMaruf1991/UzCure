import { expect, test } from '@playwright/test';

import { openStagingPlan, releaseJob, serveStagingPlan, STAGING_PLANS } from './support/staging-plan';

/*
 * THE PLAN'S LANGUAGE AND ITS COUNTS, AS THE DOCTOR READS THEM (web r9).
 *
 * Unavailable views never fall back to internal English. A plan
 * requested in ru, uz or uz-Cyrl whose requested language is not ready is
 * never drawn from its English master: the rendered DOM carries none of the
 * master's body words, and the not-ready state is stated.
 *
 * Root CG: the head's figures are each one counted message: Uzbek keeps the
 * noun singular after a number ("3 босқич", never "3 Босқичлар"), Russian
 * takes its CLDR form. The rendered text of the ards head is attached.
 */
type Dict = Record<string, unknown>;

function asNotReady(job: Dict, requested: string): Dict {
  const copy = structuredClone(job);
  const presentation = ((copy.result as Dict).__meta as Dict).presentation as Dict;
  Object.assign(presentation, {
    requested_language: requested, requested_view_language: requested, displayed_language: 'en',
    requested_state: 'UNVERIFIED', view_state: 'UNVERIFIED', available_languages: ['en'],
    fallback: { requested_language: requested, displayed_language: 'en', state: 'UNVERIFIED', reason: null },
  });
  return copy;
}
function masterWords(result: Dict): string[] {
  const words: unknown[] = [(result.plan_metadata as Dict | undefined)?.diagnosis_short];
  for (const phase of (result.phases as Dict[]) ?? []) {
    words.push(phase.phase_name, phase.goal);
    for (const exercise of (phase.exercises as Dict[]) ?? []) words.push(exercise.name);
  }
  return words.filter((value): value is string => typeof value === 'string' && value.trim().length >= 6);
}

for (const plan of STAGING_PLANS) {
  for (const requested of ['ru', 'uz', 'uz-cyrl']) {
    test(`${plan}: a ${requested} request not ready in its language draws no English master`, async ({ page }) => {
      const job = asNotReady(releaseJob(plan), requested);
      const ui = requested === 'uz-cyrl' ? 'uz-Cyrl' : requested;
      await serveStagingPlan(page, job, { language: ui });
      await page.goto(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer?job_id=${job.job_id}`);
      const root = page.getByTestId('plan-workspace');
      await expect(root.locator(`[data-plan-not-ready="${requested}"]`)).toBeVisible();
      const text = await root.innerText();
      const leaked = masterWords(releaseJob(plan).result as Dict).filter((word) => text.includes(word));
      expect(leaked, `${plan}: English master words drawn as the plan`).toEqual([]);
      // A ru/uz/uz-Cyrl plan never offers English (OWNER 1, 5ff02a60).
      for (const code of ['ru', 'uz', 'uz-cyrl']) await expect(root.locator(`[data-presentation-language="${code}"]`)).toBeVisible();
      await expect(root.locator('[data-presentation-language="en"]')).toHaveCount(0);
    });
  }
}

/* The stored plans as the release engine reads them: hip (uz), tka (ru) and
   stroke (uz-Cyrl) were requested in Uzbek or Russian and their presentations
   are UNVERIFIED; none may be drawn from its English master. */
for (const plan of ['hip', 'tka', 'stroke'] as const) {
  test(`${plan}: the stored non-English request, read as served, is a not-ready state with no English body`, async ({ page }) => {
    const job = releaseJob(plan);
    const presentation = ((job.result as Dict).__meta as Dict).presentation as Dict;
    expect(presentation.requested_language).not.toBe('en');
    await serveStagingPlan(page, job, { language: 'en' });
    await page.goto(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer?job_id=${job.job_id}`);
    const root = page.getByTestId('plan-workspace');
    await expect(root.locator(`[data-plan-not-ready="${String(presentation.requested_language)}"]`)).toBeVisible();
    const text = await root.innerText();
    expect(masterWords(job.result as Dict).filter((word) => text.includes(word))).toEqual([]);
    // A ru/uz/uz-Cyrl plan never offers English (OWNER 1, 5ff02a60).
    for (const code of ['ru', 'uz', 'uz-cyrl']) await expect(root.locator(`[data-presentation-language="${code}"]`)).toBeVisible();
    await expect(root.locator('[data-presentation-language="en"]')).toHaveCount(0);
  });
}

const ruForm = (n: number, [one, few, many]: readonly [string, string, string]) => (n % 10 === 1 && n % 100 !== 11 ? one : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? few : many);
const HEAD = {
  'uz-Cyrl': (_n: number, id: 'phases' | 'exercises' | 'medications') => ({ phases: 'босқич', exercises: 'машқ', medications: 'дори' })[id],
  ru: (n: number, id: 'phases' | 'exercises' | 'medications') => ruForm(n, ({ phases: ['этап', 'этапа', 'этапов'], exercises: ['упражнение', 'упражнения', 'упражнений'], medications: ['препарат', 'препарата', 'препаратов'] } as const)[id]),
} as const;
for (const language of ['uz-Cyrl', 'ru'] as const) {
  test(`ards head in ${language}: each figure is one counted message`, async ({ page }, testInfo) => {
    const job = releaseJob('ards');
    await serveStagingPlan(page, job, { language });
    await openStagingPlan(page, job);
    const stats = page.locator('[data-plan-stats]');
    const text = (await stats.innerText()).replace(/\s+/g, ' ').trim();
    await testInfo.attach(`ards-head-${language}.txt`, { body: text, contentType: 'text/plain' });
    console.log(`[ards head ${language}] ${text}`);
    expect(text).not.toMatch(/\d+\s+\p{L}+(?:лар|lar)(?!\p{L})/u);
    const result = job.result as Dict;
    const phases = (result.phases as Dict[]) ?? [];
    const counts = { phases: phases.length, exercises: phases.reduce((sum, phase) => sum + ((phase.exercises as unknown[]) ?? []).length, 0), medications: ((result.medication_schedule as unknown[]) ?? []).length };
    for (const id of ['phases', 'exercises', 'medications'] as const) {
      if (id === 'medications' && !counts.medications) continue;
      const figure = (await page.locator(`[data-plan-stat="${id}"]`).innerText()).replace(/\s+/g, ' ').trim();
      expect(figure, `${language} ${id}`).toBe(`${counts[id]} ${HEAD[language](counts[id], id)}`);
    }
  });
}
