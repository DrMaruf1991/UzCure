import { readFileSync } from 'node:fs';
import path from 'node:path';
import { expect, test } from '@playwright/test';
import { jobRecord, serveJobRecord } from './fixtures/job-records';
import type { GenerationCompletion } from '../src/lib/generation-completion';

test('saved presentation choices re-read each locale without regenerating or reloading the document', async ({ page }) => {
  const job = jobRecord('succeeded');
  const revision = 'a'.repeat(64);
  const reads: string[] = [];
  let writes = 0;
  let documents = 0;
  page.on('request', request => {
    if (request.isNavigationRequest() && request.resourceType() === 'document') documents += 1;
  });
  await serveJobRecord(page, job, async (route, requestPath, method) => {
    if (requestPath.startsWith('/plans/') && method !== 'GET') writes += 1;
    if (requestPath !== `/plans/jobs/${job.job_id}` || method !== 'GET') return false;
    const language = new URL(route.request().url()).searchParams.get('presentation_language') ?? 'en';
    reads.push(language);
    const result = structuredClone(job.result!);
    result.output_language = language;
    result.__meta = { presentation: {
      contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: revision,
      // requested_language is the plan's own request (fixed); the reader's choice is displayed_language.
      presentation_revision: revision, requested_language: 'en', displayed_language: language,
      requested_state: 'READY', view_state: 'READY', requested_view_language: language,
      locale_states: { en: 'READY', ru: 'READY', uz: 'READY', 'uz-cyrl': 'READY' },
      authority: 'generated', editable: language === 'en',
      available_languages: ['en', 'ru', 'uz', 'uz-cyrl'],
    } };
    // The server's presentation read states the displayed language at the job level too
    // (engine routes.py job read: output_language = presentation.displayed_language);
    // a contradictory receipt is refused by presentationReadProblem (90f5084a).
    await route.fulfill({ json: { ...job, output_language: language, result } });
    return true;
  });
  await page.goto(`/dashboard/composer?job_id=${job.job_id}`);
  const open = page.getByRole('button', { name: 'Open the plan', exact: true });
  await expect(open.or(page.getByRole('button', { name: 'Russian', exact: true })).first()).toBeVisible({ timeout: 30_000 });
  if (await open.isVisible()) await open.click();
  for (const [language, label] of [['ru', 'Russian'], ['uz', 'Uzbek (Latin)'], ['uz-cyrl', 'Uzbek (Cyrillic)'], ['en', 'English']]) {
    const button = page.getByRole('button', { name: label, exact: true });
    await expect(button).toBeVisible({ timeout: 30_000 });
    await button.click();
    await expect(page).toHaveURL(new RegExp(`presentation_language=${language}`));
    await expect(button).toHaveAttribute('aria-pressed', 'true');
    expect(reads).toContain(language);
  }
  expect(writes).toBe(0);
  expect(documents).toBe(1);
});

for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  test(`${lang}: catalogue grades retain their limited authority in the reference list`, async ({ page }) => {
    const words = JSON.parse(readFileSync(path.join(__dirname, '../src/locales', `${lang}.json`), 'utf8'));
    const job = jobRecord('succeeded');
    await serveJobRecord(page, job, undefined, lang);
    await page.goto(`/dashboard/composer?job_id=${job.job_id}`);
    const open = page.getByRole('button', { name: words['prog.action.openPlan'], exact: true });
    // f2d8d5d1: the rail's one Evidence link opens the evidence reading group (claims and references).
    const evidence = page.locator('[data-plan-nav="plan-evidence-section"]');
    await expect(open.or(evidence).first()).toBeVisible({ timeout: 30_000 });
    if (await open.isVisible()) await open.click();
    await evidence.click();
    const references = page.locator('[data-plan-section="references"]');
    const reference = references.locator('[data-reference]').filter({ hasText: 'AHA/ASA stroke rehabilitation guideline 2016' });
    await expect(reference.locator('[data-catalog-grade]')).toHaveText(`${words.planCatalogGrade} A`);
    // e1498120 (each fact once): the limited-authority note is said once for the whole list.
    const note = references.locator('[data-catalog-evidence-note]');
    await expect(note).toHaveCount(1);
    await expect(note).toBeVisible();
    await expect(note).toHaveText(words.planCatalogEvidenceNote);
  });

  test(`${lang}: incomplete languages remain explicit and the saved draft stays accessible`, async ({ page }) => {
    const words = JSON.parse(readFileSync(path.join(__dirname, '../src/locales', `${lang}.json`), 'utf8'));
    const completion: GenerationCompletion = {
      contract_version: 'generation-completion/1.0.0', state: 'incomplete', draft_available: true,
      master_revision: 'c'.repeat(64), required_languages: ['en', 'ru', 'uz', 'uz-cyrl'],
      ready_languages: ['en'], locale_states: { en: 'READY', ru: 'UNVERIFIED', uz: 'MISSING', 'uz-cyrl': 'BUDGET_EXHAUSTED' },
      reasons: ['ru:semantic_fidelity_not_verified'], initial_generation_complete: false,
    };
    // Real-shaped (engine generation_outcome.py, v1218): every settled job carries its persisted
    // outcome, and a draft whose languages are incomplete is read with its presentation receipt.
    const job = jobRecord('succeeded', { generation_completion: completion, progress_step: 'presentations_incomplete', outcome: 'draft_incomplete' });
    job.result = { ...job.result!, output_language: 'en', __meta: { ...(job.result!.__meta as Record<string, unknown>), presentation: {
      contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: completion.master_revision,
      presentation_revision: completion.master_revision, requested_language: 'en', displayed_language: 'en',
      requested_state: 'READY', authority: 'generated', editable: true, available_languages: ['en'],
      locale_states: completion.locale_states,
    } } };
    let generationRequests = 0;
    await serveJobRecord(page, job, async (_route, requestPath, method) => {
      if (requestPath === '/plans/jobs' && method === 'POST') generationRequests += 1;
      return false;
    }, lang);
    await page.goto(`/dashboard/composer?job_id=${job.job_id}`);
    await expect(page.getByRole('status').filter({ hasText: words['prog.state.planIncompleteBody'] }).first()).toBeVisible({ timeout: 60_000 });
    await expect(page.getByText(words['prog.state.planReadyBody'], { exact: true })).toHaveCount(0);
    const open = page.getByRole('button', { name: words['prog.action.openPlan'], exact: true });
    if (await open.isVisible()) await open.click();
    await expect(page.locator('[data-generation-completion="incomplete"]')).toBeVisible({ timeout: 30_000 });
    await page.reload();
    await expect(page.getByRole('status').filter({ hasText: words['prog.state.planIncompleteBody'] }).first()).toBeVisible({ timeout: 30_000 });
    // Said once: the READY view carries exactly one statement of the incompleteness.
    await expect(page.getByText(words['prog.state.planIncompleteBody'], { exact: true })).toHaveCount(1);
    // A language that is not ready is its own screen with its own statement; the notice is not doubled there.
    await page.goto(`/dashboard/composer?job_id=${job.job_id}&presentation_language=ru`);
    await expect(page.locator('[data-plan-not-ready="ru"]')).toBeVisible({ timeout: 30_000 });
    await expect(page.locator('[data-generation-completion="incomplete"]')).toHaveCount(0);
    expect(generationRequests).toBe(0);
  });
}
