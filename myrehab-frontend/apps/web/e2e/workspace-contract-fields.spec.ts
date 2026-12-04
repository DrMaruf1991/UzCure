/* The fields the backend sends reach the doctor, and the one video mutation
 * the media contract allows is the one the screen makes (A-FE-5, A-FE-6, C8). */
import { readFileSync } from 'node:fs';
import path from 'node:path';

import { expect, test, type Page } from '@playwright/test';

import { serveJobRecord, type ExtraRoute } from './fixtures/job-records';
import { demonstrationWebm } from './fixtures/media/demonstration';
import { workspaceJob, workspaceEditExchange, workspaceMediaExchange } from './fixtures/workspace-variants';
import { browserDecisionExchange } from './fixtures/browser-variants';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const WEB = path.resolve(__dirname, '..');

async function openPlan(page: Page, extra?: ExtraRoute) {
  const job = workspaceJob();
  await serveJobRecord(page, job, extra);
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`, { waitUntil: 'domcontentloaded' });
  await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
  return job;
}


test('attaching a video previews and confirms it, and never writes a raw URL through /edit (C8)', async ({ page }) => {
  const captured = workspaceMediaExchange();
  const job = captured.job;
  const video = demonstrationWebm();
  const preview = captured.preview.body;
  const base = `/plans/jobs/${job.job_id}`;
  const sent: Array<{ path: string; body: unknown }> = [];
  const contentReads: string[] = [];
  await serveJobRecord(page, job, async (route, path, method) => {
    if (method === 'POST' && path.startsWith(`${base}/`)) sent.push({ path, body: route.request().postDataJSON() });
    const answer = (value: { status: number; body: unknown }) => route.fulfill({ status: value.status, contentType: 'application/json', body: JSON.stringify(value.body) });
    if (path === `${base}/media/preview` && method === 'POST') { await answer(captured.preview); return true; }
    if (path === `${base}/media/${preview.asset_id}/playback` && method === 'POST') { await answer(captured.playback); return true; }
    if (path === captured.playback.body.playback_path && method === 'GET') { await route.fulfill({ status: 200, contentType: 'video/webm', body: video }); return true; }
    if (path === preview.preview_path) { contentReads.push(path); await route.fulfill({ status: 200, contentType: 'video/webm', body: video }); return true; }
    if (path === `${base}/media/${preview.asset_id}/inspect` && method === 'POST') { await answer(captured.inspect); return true; }
    if (path === `${base}/media/${preview.asset_id}/confirm` && method === 'POST') {
      Object.assign(job, captured.confirmedJob);
      await answer(captured.confirm); return true;
    }
    return false;
  });
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
  await expect(page.locator('#plan-decision')).toHaveAttribute('data-review-contract', 'available');
  const row = page.locator('[data-exercise-row][data-exercise-path="phases.0.exercises.1"]');
  await row.locator('[data-media-add]').click();
  await row.getByLabel('Add video', { exact: true }).fill(captured.preview_request.source_url);
  await row.getByRole('button', { name: 'Preview', exact: true }).click();
  const viewer = page.locator('[data-media-viewer]');
  await expect(viewer.locator('[data-media-play]')).toBeEnabled({ timeout: 15_000 });
  await expect(row.getByRole('button', { name: 'Use this demonstration' })).toBeDisabled();
  await viewer.locator('[data-media-play]').click();
  await page.keyboard.press('Escape');
  await expect(row.getByRole('button', { name: 'Use this demonstration' })).toBeEnabled({ timeout: 15_000 });
  await row.getByRole('button', { name: 'Use this demonstration' }).click();
  await expect.poll(() => sent.map(item => item.path)).toEqual([
    `${base}/media/preview`, `${base}/media/${preview.asset_id}/playback`,
    `${base}/media/${preview.asset_id}/inspect`, `${base}/media/${preview.asset_id}/confirm`,
  ]);
  expect(sent[0].body).toEqual(captured.preview_request);
  expect(sent[2].body).toEqual(captured.inspect_request);
  expect(sent[3].body).toEqual(captured.confirm_request);
  expect(contentReads, 'protected bytes are never fetched whole by script').toEqual([]);
  await expect(row.getByRole('button', { name: 'Watch demonstration' })).toBeVisible();
});

test('CSP media-src lists exactly the places a demonstration can play from (C8)', () => {
  const config = JSON.parse(readFileSync(path.join(WEB, 'public/static-export.config.json'), 'utf8'));
  const directives = String(config.globalHeaders['Content-Security-Policy']).split(';').map((d) => d.trim());
  const media = directives.find((d) => d.startsWith('media-src'))!.split(/\s+/).slice(1);
  // The API origin is a place a demonstration plays from: a protected plan
  // demonstration streams from apiUrl(playback_path) (lib/media-playback.ts).
  // scripts/content-security-policy.mjs is the one source of this list.
  expect(media.sort()).toEqual(["'self'", 'blob:', 'https://api.uzcure.com'].sort());
  expect(directives.find((d) => d.startsWith('connect-src'))).toContain('https://api.uzcure.com');
});

test("every claim's provenance is on the plan, with its PubMed sources (A-FE-5)", async ({ page }) => {
  await openPlan(page);
  await page.locator('[data-plan-navigation] [data-plan-nav="plan-evidence-section"]').click();
  const claims = page.locator('#claims');
  await expect(claims).toContainText('Stand two minutes unsupported');
  await expect(claims).toContainText('Patient record and evidence');
  await expect(claims).toContainText('Applicability needs review');
  await expect(claims).toContainText('Conflict check not recorded');
  await expect(claims.getByRole('link', { name: '26884604' })).toHaveAttribute('href', 'https://pubmed.ncbi.nlm.nih.gov/26884604/');
});

/* C4 findings are not patient safety alerts: their own section, a neutral
 * heading, no allergy mark, each one located, its wording in the doctor's
 * language (final review I2). The backend's internal detail ("1 clinical
 * section(s) are empty…") stays in the operator record: bdda1a34 projects it
 * out of the doctor's screen (doctorFindingDetail).
 * The fixture's rows are what the local stack emits (P3 final fix, item 2e). */
test('a server-owned verification finding is located and decided once, apart from patient alerts (C4)', async ({ page }) => {
  const captured = browserDecisionExchange();
  await serveJobRecord(page, captured.job);
  await page.goto(`${basePath}/dashboard/composer?job_id=${captured.job.job_id}`);
  await expect(page.locator('#plan-decision')).toHaveAttribute('data-review-contract', 'available');
  await page.locator('[data-plan-safety-toggle]').click();
  const task = page.locator('[data-review-task-kind="finding_group"]');
  await expect(task).toHaveCount(1);
  await expect(task).toHaveAttribute('data-review-task-severity', 'critical');
  await expect(task).not.toContainText('Safety alerts for this patient');
  const decision = task.locator('[data-decision-for="f-decide-1"]');
  await expect(decision).toHaveCount(1);
  await expect(decision.locator('input[type="radio"]:checked')).toHaveCount(0);
  await expect(task).not.toContainText('section(s)');
  await expect(task).toContainText('No decision recorded');
  await decision.getByLabel('Acknowledge', { exact: true }).check();
  await expect(decision.getByLabel('Acknowledge', { exact: true })).toBeChecked();
  await expect(page.locator('[data-decision-for="f-decide-1"]')).toHaveCount(1);
});

/* claim_path is the plan's own dotted, zero-based path (backend
 * llm_functions.py claim_path, candidate_pipeline.py consequential_plan_leaves)
 * or a fact's `facts[i]`. A path this screen cannot place shows no location:
 * never a raw code (bdda1a34), never a section it is not in ("Overview"). */
test('unproven historical row identities never acquire a guessed location from claim_path (C4)', async ({ page }) => {
  const job = workspaceJob('locations');
  const findings = job.result!.findings as Array<{ finding_id: string; row?: { path: string | null; delivered: boolean | null } }>;
  // The current server explicitly projected these legacy references as
  // unproven. The original test guessed locations from their old indices.
  for (const id of ['f1', 'f2', 'f3']) {
    expect(findings.find(finding => finding.finding_id === id)?.row).toEqual({ occurrence_id: null, path: null, delivered: null });
  }
  await serveJobRecord(page, job, undefined, 'ru');
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('html')).toHaveAttribute('lang', 'ru');
  await expect(page.locator('#plan-decision')).toHaveAttribute('data-review-contract', 'available');
  await page.locator('[data-plan-safety-toggle]').click();
  await expect(page.locator('[data-review-task-show="phases.0.goal"]')).toHaveCount(0);
  await expect(page.locator('[data-review-task-show="phases.0.exercises.2"]')).toHaveCount(0);
  await expect(page.locator('[data-review-task-show="safety_alerts.1"]')).toHaveCount(0);
  await expect(page.locator('[data-plan-review-queue]')).not.toContainText(/fixture-exercise|statements\.4|phases\.0|safety_alerts/);
  await expect(page.locator('[data-plan-review-queue]')).toContainText('Проверка не вынесла заключения по этой части');
});

/* Where a finding is on screen is the SERVER's answer (plan-review/1.2.0
 * findings[i].row, engine root 4.1): the client never shifts a path by
 * withheld rows. scripts/test-row-identity.cjs holds that invariant. */

/* Every C4 code the backend can put in result.findings, read off the backend
 * beside this checkout: c4_findings turns each pipeline finding into a row
 * with message_key `finding.{KIND}` (candidate_runner.py), from the kinds
 * candidate_pipeline.py appends and the policy engine's RULE_KINDS
 * (policy/bundle.py). A kind added there without words here fails. */
test('every finding code the backend can emit is written in all four languages (C4)', () => {
  const backend = path.resolve(process.env.UZCURE_ENGINE_V2_DIR ?? process.env.UZCURE_BACKEND_ROOT ?? path.resolve(WEB, '../../../rehab-generation-engine-v2'), 'app/features/plan_generation');
  const source = readFileSync(path.join(backend, 'application/candidate_pipeline.py'), 'utf-8');
  /* Availability notices share the `"kind":` spelling but are not findings:
     they go to __meta.safety.availability_notices, never through c4_findings
     (candidate_runner.py plan.findings = c4_findings(outcome.findings)), and
     the plan screen does not show them (removed with "Clinical context needing
     review", 2026-09-25). Each such call is cut out, to its balanced closing
     parenthesis, before the finding kinds are read. */
  const noticeCalls: string[] = [];
  let pipeline = source;
  for (let at = pipeline.indexOf('availability_notices.'); at >= 0; at = pipeline.indexOf('availability_notices.', at)) {
    const open = pipeline.indexOf('(', at);
    let depth = 0;
    let end = open;
    for (; end < pipeline.length; end++) {
      if (pipeline[end] === '(') depth++;
      else if (pipeline[end] === ')' && --depth === 0) break;
    }
    noticeCalls.push(pipeline.slice(at, end + 1));
    pipeline = pipeline.slice(0, at) + pipeline.slice(end + 1);
  }
  const noticeKinds = [...new Set(noticeCalls.flatMap((call) => [...call.matchAll(/"kind":\s*"([a-z_]+)"/g)].map((m) => m[1])))].sort();
  expect(noticeKinds).toEqual(['content_withheld', 'section_not_stated']);
  const runner = readFileSync(path.join(backend, 'application/candidate_runner.py'), 'utf-8');
  const bundle = readFileSync(path.join(backend, 'policy/bundle.py'), 'utf-8');
  const authority = readFileSync(path.join(backend, 'application/content_authority.py'), 'utf-8');
  expect(runner).toContain('message_key=withholding_message_key(finding, code)');
  expect(authority).toContain('else f"finding.{code}"');
  const statementCode = authority.match(/STATEMENT_MESSAGE_KEY = "finding\.([A-Z_]+)"/)?.[1];
  expect(statementCode).toBe('UNVERIFIED_STATEMENTS_WITHHELD');
  const ruleKinds = bundle.match(/RULE_KINDS: tuple\[str, \.\.\.\] = \(([\s\S]*?)\n\)/)?.[1] ?? '';
  const codes = [...new Set([
    statementCode!,
    ...[...pipeline.matchAll(/"kind":\s*"([a-z_]+)"/g)].map((m) => m[1].toUpperCase()),
    ...[...pipeline.matchAll(/"kind":\s*fp\.FailureKind\.([A-Z_]+)\.value/g)].map((m) => m[1]),
    ...[...pipeline.matchAll(/"rule_kind":\s*"([A-Z_]+)"/g)].map((m) => m[1]),
    ...[...ruleKinds.matchAll(/"([A-Z_]+)"/g)].map((m) => m[1]),
  ])].sort();
  expect(codes).toContain('UNDISCLOSED_EMPTY_SECTIONS');
  expect(codes).toContain('FACT_SUPERSEDED_BY_CLINICIAN');
  // 24 finding kinds once the two availability notices are no longer counted.
  expect(codes.length).toBeGreaterThanOrEqual(24);
  const missing = Object.fromEntries(
    ['en', 'ru', 'uz', 'uz-Cyrl'].map((tag) => {
      const corpus = JSON.parse(readFileSync(path.join(WEB, 'src/locales', `${tag}.json`), 'utf-8')) as Record<string, string>;
      return [tag, codes.filter((code) => typeof corpus[`finding.${code}`] !== 'string' || !corpus[`finding.${code}`].trim())];
    }),
  );
  expect(missing).toEqual({ en: [], ru: [], uz: [], 'uz-Cyrl': [] });
});

test('two occurrences with one name keep separate editable identities (A-FE-6)', async ({ page }) => {
  const captured = workspaceEditExchange();
  const job = captured.job;
  let sent: unknown = null;
  await serveJobRecord(page, job, async (route, path, method) => {
    if (method !== 'POST' || path !== `/plans/jobs/${job.job_id}/edit`) return false;
    sent = route.request().postDataJSON();
    Object.assign(job, captured.editedJob);
    await route.fulfill({ status: captured.edit_response.status, contentType: 'application/json', body: JSON.stringify(captured.edit_response.body) });
    return true;
  });
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`);
  await expect(page.locator('#plan-decision')).toHaveAttribute('data-review-contract', 'available');
  const first = page.locator('[data-exercise-row][data-exercise-path="phases.0.exercises.0"]');
  const second = page.locator('[data-exercise-row][data-exercise-path="phases.0.exercises.1"]');
  await expect(first).toContainText('Sit-to-stand from a raised chair');
  await expect(second).toContainText('Sit-to-stand from a raised chair');
  await second.locator('[data-exercise-menu]').click();
  await page.getByRole('menuitem', { name: 'Edit exercise', exact: true }).click();
  await expect(page.locator('input[name="sets"]')).toHaveCount(1);
  await second.locator('input[name="sets"]').fill('4');
  await second.getByRole('button', { name: 'Save exercise', exact: true }).click();
  await expect.poll(() => sent).toEqual(captured.edit_request);
  await expect(first).toContainText('3 × 8');
  await expect(second).toContainText('4 × 5');
});

test('"Save a copy" saves the plan without the engine\'s audit block', async ({ page }) => {
  await openPlan(page);
  const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: 'Save a copy' }).click()]);
  const saved = JSON.parse(readFileSync((await download.path())!, 'utf8'));
  expect(saved.__meta).toBeUndefined();
  expect(saved.schema_version).toBe('uzcure-plan-copy/1.0.0');
  expect(saved.plan.__meta).toBeUndefined();
  expect(saved.plan.phases[0].exercises).toHaveLength(3);
});
