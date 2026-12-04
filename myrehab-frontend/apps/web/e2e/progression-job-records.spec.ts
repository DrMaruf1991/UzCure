/* Every C3/C4 phase and terminal state, from the recorded job records, as the
 * progression renders it. The outer ring is read off the arc the SVG draws, so
 * the test sees what the doctor sees: completed phases over three (A-FE-1). */
import { readFileSync } from 'node:fs';
import path from 'node:path';

import { expect, test, type Page } from '@playwright/test';

import { jobRecord, serveJobRecord, type JobRecordName } from './fixtures/job-records';
import type { JobRecord } from '../src/lib/job-contract';
import en from '../src/locales/en.json';
import { countOf, locale, progression, rowStates, words, type CopyRef } from './support/progression';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

/** The share of the lifecycle ring that is drawn; 0 when no arc is drawn. */
/* The share of the ring that is complete, read off the dial that is drawn
   (GenerationDial states the segments it draws in data-segments): its done
   segments over three. The count it prints is checked separately, so a dial
   that drew one thing and printed another fails. */
async function ringShare(page: Page): Promise<number> {
  const segments = (await page.locator('[data-generation-dial]').getAttribute('data-segments')) ?? '';
  return segments.split(',').filter((state) => state === 'done').length / 3;
}

async function open(page: Page, name: JobRecordName, overrides: Partial<JobRecord> = {}) {
  const job = jobRecord(name, { poll_after_ms: 60_000, ...overrides });
  await serveJobRecord(page, job);
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`, { waitUntil: 'domcontentloaded' });
  const stage = page.locator('[data-screen="progress"]');
  await stage.waitFor({ state: 'visible', timeout: 60_000 });
  return { job, stage };
}

/* Per record: the row states, the share of the ring, what the dial's centre
   names (where the run is), and what the running phase says it is doing. */
const LIVE: Array<[JobRecordName, string, number, CopyRef | null, string | null]> = [
  ['queued', 'todo,todo,todo', 0, null, null],
  ['waiting-for-capacity', 'todo,todo,todo', 0, null, null],
  ['assess-running', 'current,todo,todo', 0, locale('prog.phase.understanding'), null],
  ['retrieve-evidence-running', 'done,current,todo', 1 / 3, locale('prog.phase.constructing'), 'prog.work.retrieve'],
  ['author-running', 'done,current,todo', 1 / 3, locale('prog.phase.constructing'), 'prog.work.select'],
  ['verify-running', 'done,done,current', 2 / 3, locale('prog.phase.verifying'), 'prog.work.claims'],
  ['repair-running', 'done,done,current', 2 / 3, { table: 'stage', key: 'repair_rejected_artifact_paths' }, 'prog.work.repair'],
  ['awaiting-restart', 'done,todo,todo', 1 / 3, null, null],
  ['resuming-after-restart', 'done,todo,todo', 1 / 3, null, null],
];

for (const [name, states, share, centre, work] of LIVE) {
  test(`${name}: the ring is the completed phases over three`, async ({ page }) => {
    const { stage } = await open(page, name);
    await expect.poll(async () => rowStates(await progression(page))).toBe(states);
    const condition = await progression(page);
    expect(condition.state).toBe('live');
    expect(countOf(condition)).toBe(`${Math.round(share * 3)}/3`);
    expect(await ringShare(page)).toBeCloseTo(share, 2);
    const dial = stage.locator('[data-generation-dial]');
    // Accessibility, the visible count and the drawn ring share the same
    // record-derived tally; a localization function's arity is not progress.
    await expect(dial).toHaveAttribute('aria-valuemin', '0');
    await expect(dial).toHaveAttribute('aria-valuenow', String(condition.count!.done));
    await expect(dial).toHaveAttribute('aria-valuemax', String(condition.count!.total));
    await expect(dial).toHaveAttribute('aria-valuetext', `${Math.round(share * 3)}/3`);
    // The heading names the run; the centre names where it is.
    expect(condition.title).toEqual({ table: 'run', key: 'runTitle' });
    await expect(stage.locator('#gen-progress-title')).toHaveText(words(condition.title));
    if (centre) expect(condition.centre).toEqual(centre);
    await expect(stage.locator('[data-progression-centre]')).toHaveText(words(condition.centre));
    if (work) expect(condition.work).toContainEqual(locale(work));
  });
}

const SETTLED: Array<[JobRecordName, string, string, number]> = [
  ['needs-clinician-input', 'clinical_review_required', 'done,todo,todo', 1 / 3],
  ['failed-technical-retryable', 'technical_failure', 'done,blocked,todo', 1 / 3],
  ['failed-technical-contract-changed', 'technical_failure', 'done,blocked,todo', 1 / 3],
  ['cancelled', 'generation_held', 'done,todo,todo', 1 / 3],
  ['failed-data-policy-block', 'generation_held', 'blocked,todo,todo', 0],
  ['failed-data-consent-missing', 'generation_held', 'todo,todo,todo', 0],
];

for (const [name, outcome, states, share] of SETTLED) {
  test(`${name}: settles as ${outcome} with the ring at the phases it finished`, async ({ page }) => {
    const { stage } = await open(page, name);
    await expect(stage).toHaveAttribute('data-progression-state', outcome);
    const condition = await progression(page);
    expect(condition.outcome?.id).toBe(outcome);
    expect(rowStates(condition)).toBe(states);
    expect(await ringShare(page)).toBeCloseTo(share, 2);
  });
}

/* needs-clinician-input.json is the record GET /plans/jobs/{id} returns for a
 * real layer-1 hold, built by the backend's own code at 0dda1ede (its
 * test_the_job_record_carries_the_c4_hold.py hold, with a laterality
 * contradiction a single source makes with itself). */
test('a clinical hold names each reason in the doctor\'s words, with the record\'s detail (C4)', async ({ page }) => {
  const { stage } = await open(page, 'needs-clinician-input');
  const detail = stage.locator('[data-progression-detail]');
  await expect(detail.locator('[data-hold-reason="acute_signal_present"]')).toContainText('The record carries an acute warning sign that has not been ruled out');
  await expect(detail.locator('[data-hold-reason="acute_risk_unresolved"]')).toContainText('An acute risk this case raises was not resolved');
  await expect(detail).toContainText('Confirm whether acute-chest-pain is present now, and its current status.');
  await expect(detail).not.toContainText('The record does not name a reason for this stop.');
});

test('a hold with reasons and no assessment still says the record holds nothing more (C4)', async ({ page }) => {
  const held = jobRecord('needs-clinician-input');
  const { stage } = await open(page, 'needs-clinician-input', { result: { hold: held.result!.hold } });
  const detail = stage.locator('[data-progression-detail]');
  await expect(detail.locator('[data-hold-reason]')).toHaveCount(2);
  // The screen never implies an absence of danger: it says the record holds nothing more.
  await expect(detail).toContainText(en['prog.held.noEvidence']);
});

/* The record's phases say where a C3 hold stopped: understanding done, at
 * assess_patient_context, nothing active (final review M5). */
test('a held record says the phase it stopped in (C3)', async ({ page }) => {
  const { stage } = await open(page, 'needs-clinician-input');
  await expect(stage.getByText('Stopped in: Understanding the patient')).toBeVisible();
  await expect(stage.getByText('The record does not name the phase this run stopped in.')).toHaveCount(0);
});

/* The three-layer runner's hold detail and assessment lines are its own
 * English sentences and policy formulas (candidate_runner.py, which stamps
 * `pipeline: "three-layer"` on the assessment), not text in the plan's
 * language (final review I5). */
test('a three-layer held record marks the backend\'s English as English, whatever the plan language (C4)', async ({ page }) => {
  const { stage } = await open(page, 'needs-clinician-input', { output_language: 'ru' });
  const detail = stage.locator('[data-progression-detail]');
  await expect(detail.locator('[data-hold-reason="acute_signal_present"] [lang]')).toHaveAttribute('lang', 'en');
  await expect(detail.locator('[data-hold-reason="acute_signal_present"] [lang="en"]')).toHaveText('acute-chest-pain: state UNCERTAIN; policy requires HOLD');
  const langs = await detail.locator('[data-detail-group] [data-detail-item]').evaluateAll((items) => items.map((item) => item.getAttribute('lang')));
  expect(langs.length).toBeGreaterThanOrEqual(3);
  expect(langs.every((lang) => lang === 'en'), JSON.stringify(langs)).toBe(true);
});

/* The incumbent writes its assessment in the clinician's or the patient's
 * language (be70c935 clinical_safety_interpreter), and c4_hold passes its
 * requests through as hold details, so an incumbent or legacy record keeps
 * the plan language it always had (re-review, New Breakage 2). */
test('an incumbent held record keeps the plan language on its detail (C4)', async ({ page }) => {
  const request = 'Уточните текущее артериальное давление в покое.';
  const { stage } = await open(page, 'needs-clinician-input', {
    output_language: 'ru',
    result: {
      artifact_type: 'clinical_context_assessment',
      required_clinician_inputs: [request],
      uncertainty: ['Неясно, была ли боль в груди при нагрузке.'],
      hold: { kind: 'clinical', reasons: [{ code: 'clinical_review_required', message_key: 'prog.held.clinicianInputRequired', detail: request }] },
    },
  });
  const detail = stage.locator('[data-progression-detail]');
  await expect(detail.locator('[data-hold-reason="clinical_review_required"] [lang]')).toHaveAttribute('lang', 'ru');
  const langs = await detail.locator('[data-detail-group] [data-detail-item]').evaluateAll((items) => items.map((item) => item.getAttribute('lang')));
  expect(langs).toEqual(['ru', 'ru']);
});

/* Only lines the runner writes for a finding about its own work are operator
 * notes (candidate_runner.clinical_context_assessment's last branch: the kind,
 * underscores as spaces). A contradiction (`{kind}: …`), an uncertain acute
 * sign (`{rule_id}: …`) and a required input labelled with a plan path are
 * clinical and stay in their groups (final review M1). */
test('contradictions, uncertain acute signs and path-labelled inputs stay in their clinical groups; operator notes do not', async ({ page }) => {
  const held = jobRecord('needs-clinician-input');
  const { stage } = await open(page, 'needs-clinician-input', {
    result: {
      ...held.result!,
      required_clinician_inputs: ['phases.1.goal: This draft item did not pass independent verification.', 'diet: The supplied facts or evidence do not establish this prescription.'],
      clinical_data_conflicts: ['laterality: the referral says right knee, the imaging report says left — sources case_history and imaging_report disagree; policy: HOLD'],
      uncertainty: ['acute_chest_pain: state UNCERTAIN; policy requires HOLD', 'fact source quote aligned: 1 quotation(s) realigned to their own source span without a provider call; no number changed.'],
    },
  });
  const detail = stage.locator('[data-progression-detail]');
  const group = (title: string) => detail.locator('[data-detail-group]').filter({ has: page.getByRole('heading', { name: title }) });
  await expect(group('Values the assessment asked for')).toContainText('phases.1.goal: This draft item did not pass independent verification.');
  await expect(group('Values the assessment asked for')).toContainText('diet: The supplied facts or evidence do not establish this prescription.');
  await expect(group('Contradictions found in the record')).toContainText('laterality: the referral says right knee');
  await expect(group('What the case leaves uncertain')).toContainText('acute_chest_pain: state UNCERTAIN; policy requires HOLD');
  await expect(detail).not.toContainText('provider call');
  await expect(detail).not.toContainText('fact source quote aligned');
  // Every group is open on the page: nothing here sits behind a disclosure.
  await expect(detail.locator('[data-disclosure-toggle]')).toHaveCount(0);
});

/* A technical failure no retry can change: the backend says so and marks it
 * retryable false (candidate_pipeline.py _evidence_not_found,
 * _registry_pool_empty; generation_episode.py classifies both VALIDATION). */
for (const [code, reason] of [
  ['CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND', 'Published evidence was not found for all of the evidence questions this case requires, so no plan was written. Retrying this generation would not change that; revise the case before generating again.'],
  ['CANDIDATE_TECHNICAL_FAILURE:REGISTRY_POOL_EMPTY', 'The exercise library has no exercise that matches this case yet, so no plan was written. Retrying will not change that until exercises are added; tell the clinic administrator.'],
] as const) {
  test(`${code.split(':')[1]}: says why, offers no retry, and leads back to the case without promising one`, async ({ page }) => {
    const { stage } = await open(page, 'failed-technical-retryable', { error_code: code, failure_class: 'validation', retryable: false });
    await expect(stage).toHaveAttribute('data-progression-state', 'technical_failure');
    await expect(stage.locator('[data-outcome-reason]')).toHaveText(reason);
    await expect(stage.getByRole('button', { name: 'Retry this generation' })).toHaveCount(0);
    await expect(stage.getByRole('button', { name: 'Back to the case', exact: true })).toBeVisible();
    await expect(stage.getByText('Back to the case to generate again')).toHaveCount(0);
  });
}

/* The server MERGES `hold` into the stored assessment (backend routes.py
 * get_plan_job: `{**result, "hold": c4_hold(result)}`), so a real held record
 * carries both, and the doctor must see both: the reasons, and the values,
 * contradictions and risks the assessment wrote. The record below is the
 * shape backend test_the_job_record_carries_the_c4_hold.py asserts. */
test('a held record shows the hold\'s reasons AND the assessment beside them (C4)', async ({ page }) => {
  const { stage } = await open(page, 'needs-clinician-input', {
    result: {
      artifact_type: 'clinical_context_assessment',
      required_clinician_inputs: ['Confirm whether acute-chest-pain is present now, and its current status.'],
      clinical_data_conflicts: ['operated side: case text names the left knee; the referral names the right knee'],
      uncertainty: ['acute-chest-pain: state UNCERTAIN; policy requires HOLD'],
      hold: {
        kind: 'clinical',
        reasons: [
          { code: 'acute_signal_present', message_key: 'prog.held.acuteSignalPresent', detail: 'acute-chest-pain: state UNCERTAIN; policy requires HOLD' },
          { code: 'fact_contradiction', message_key: 'prog.held.factContradiction', detail: 'operated side: case text names the left knee; the referral names the right knee' },
        ],
      },
    },
  });
  const detail = stage.locator('[data-progression-detail]');
  await expect(detail).toHaveAttribute('data-progression-detail', 'clinical_context_assessment');
  await expect(detail.locator('[data-hold-reason]')).toHaveCount(2);
  await expect(detail.locator('[data-hold-reason="acute_signal_present"]')).toContainText('The record carries an acute warning sign that has not been ruled out');
  await expect(detail.locator('[data-hold-reason="acute_signal_present"]')).toContainText('acute-chest-pain: state UNCERTAIN; policy requires HOLD');
  await expect(detail.locator('[data-hold-reason="fact_contradiction"]')).toContainText('The record contradicts itself on a fact the plan depends on');
  // ...and the assessment's own groups, verbatim, beside the reasons.
  await expect(detail).toContainText('Values the assessment asked for');
  await expect(detail).toContainText('Confirm whether acute-chest-pain is present now, and its current status.');
  await expect(detail).toContainText('Contradictions found in the record');
  await expect(detail).toContainText('What the case leaves uncertain');
  await expect(detail).not.toContainText('The record does not name a reason for this stop.');
});

/* Every `message_key` the backend can put in `result.hold.reasons`
 * (candidate_runner.py: _HOLD_REASONS and c4_hold's clinician-input row),
 * read off the backend beside this checkout, exists in all four languages.
 * The screen renders it through t(key, ""), so a missing key would print the
 * "no reason" line over a hold that names one. */
test('every hold reason the backend can send is written in all four languages (C4)', () => {
  const web = path.resolve(__dirname, '..');
  const backend = path.resolve(process.env.UZCURE_ENGINE_V2_DIR ?? path.resolve(web, '../../../rehab-generation-engine-v2'));
  const runner = readFileSync(
    path.join(backend, 'app/features/plan_generation/application/candidate_runner.py'),
    'utf-8',
  );
  const keys = [...new Set([...runner.matchAll(/"(prog\.held\.[A-Za-z]+)"/g)].map((m) => m[1]))];
  expect(keys).toContain('prog.held.clinicianInputRequired');
  expect(keys.length).toBeGreaterThanOrEqual(7);
  const missing = Object.fromEntries(
    ['en', 'ru', 'uz', 'uz-Cyrl'].map((tag) => {
      const bundle = JSON.parse(readFileSync(path.join(web, 'src/locales', `${tag}.json`), 'utf-8')) as Record<string, string>;
      return [tag, keys.filter((key) => typeof bundle[key] !== 'string' || !bundle[key].trim())];
    }),
  );
  expect(missing).toEqual({ en: [], ru: [], uz: [], 'uz-Cyrl': [] });
});

test('the server\'s outcome kind decides, before the code: a clinical stop is a hold whatever its code says (C3)', async ({ page }) => {
  // LLM_TIMEOUT, class transient, reads as a technical failure by its code; outcome_kind says clinical.
  const { stage } = await open(page, 'failed-technical-retryable', { outcome_kind: 'clinical', retryable: false });
  await expect(stage).toHaveAttribute('data-progression-state', 'generation_held');
  await expect(stage.getByRole('button', { name: 'Retry this generation' })).toHaveCount(0);
});

/* A `data`-class failure is a policy or record precondition. The server sends
 * it as outcome_kind "technical", retryable false (generation_episode
 * public_failure); it keeps the hold presentation, never "This says nothing
 * about the patient", and offers no retry. Only a transient or validation
 * failure is a TECHNICAL FAILURE (coordinator ruling on P3-T4, 2026-09-13). */
const NOT_ABOUT_THE_PATIENT = /says nothing about the patient/;

test('a policy block (data class) reads as the block it is, with no retry', async ({ page }) => {
  const { stage } = await open(page, 'failed-data-policy-block');
  await expect(stage).toHaveAttribute('data-progression-state', 'generation_held');
  await expect(stage.locator('[data-outcome-reason]')).toHaveText('Clinical policy blocked this case, so no rehabilitation plan was written.');
  await expect(stage.locator('[data-progression-outcome]')).not.toContainText(NOT_ABOUT_THE_PATIENT);
  await expect(stage.getByRole('button', { name: 'Retry this generation' })).toHaveCount(0);
});

test('a historical retired consent-code record retains its data hold without inventing a current consent gate', async ({ page }) => {
  const { stage } = await open(page, 'failed-data-consent-missing');
  await expect(stage).toHaveAttribute('data-progression-state', 'generation_held');
  await expect(stage.locator('[data-outcome-reason]')).toHaveText(en['prog.failure.recordedReason']);
  await expect(stage.locator('[data-progression-outcome]')).not.toContainText('This patient has not yet agreed to AI-assisted planning.');
  await expect(stage.locator('[data-progression-outcome]')).not.toContainText('AI_CONSENT_MISSING');
  await expect(stage.locator('[data-progression-outcome]')).not.toContainText(NOT_ABOUT_THE_PATIENT);
  await expect(stage.getByRole('button', { name: 'Retry this generation' })).toHaveCount(0);
});

test('a transient failure is a TECHNICAL FAILURE: nothing about the patient, and the retry is offered', async ({ page }) => {
  const { job, stage } = await open(page, 'failed-technical-retryable');
  expect([job.outcome_kind, job.failure_class, job.retryable]).toEqual(['technical', 'transient', true]);
  await expect(stage).toHaveAttribute('data-progression-state', 'technical_failure');
  await expect(stage.locator('[data-outcome-body]')).toHaveText('A verified plan is not available for review.');
  await expect(stage.getByRole('button', { name: 'Retry this generation' })).toBeVisible();
});

test('a retryable technical failure offers the retry on the same job', async ({ page }) => {
  const { stage } = await open(page, 'failed-technical-retryable');
  await expect(stage.getByRole('button', { name: 'Retry this generation' })).toBeVisible();
  await expect(stage.getByText(/runs every step again/)).toHaveCount(0);
});

test('a contract change is retryable, and the screen says the retry is a full new run (C5)', async ({ page }) => {
  const { stage } = await open(page, 'failed-technical-contract-changed');
  await expect(stage).toHaveAttribute('data-progression-state', 'technical_failure');
  await expect(stage.getByText('Restarting will repeat the preparation from the beginning.')).toBeVisible();
  await expect(stage.getByRole('button', { name: 'Retry this generation' })).toBeVisible();
});

test('under reduced motion the instrument does not animate', async ({ browser }) => {
  const context = await browser.newContext({ reducedMotion: 'reduce' });
  const page = await context.newPage();
  const { stage } = await open(page, 'author-running');
  /* The dial is drawn on a canvas; it states the motion mode it read from the
     reduced-motion preference (generation-dial.tsx data-motion), and under
     "reduced" it runs no orbit, pulse or completion sweep. */
  await expect(stage.locator('[data-generation-dial]')).toHaveAttribute('data-motion', 'reduced');
  await context.close();
});

test('a refresh reproduces the same picture, milestones included', async ({ page }) => {
  await open(page, 'verify-running');
  const picture = async () => {
    const condition = await progression(page);
    const segments = ((await page.locator('[data-generation-dial]').getAttribute('data-segments')) ?? '').split(',').filter(Boolean);
    return { states: rowStates(condition), ring: countOf(condition), nodes: segments.length, settled: segments.filter((state) => state === 'done').length };
  };
  await expect.poll(async () => countOf(await progression(page))).toBe('2/3');
  const before = await picture();
  expect(before).toEqual({ states: 'done,done,current', ring: '2/3', nodes: 3, settled: 2 });
  await page.reload();
  await expect.poll(async () => countOf(await progression(page))).toBe('2/3');
  expect(await picture()).toEqual(before);
});

/* A PRODUCED PLAN OPENS AS THE PLAN (2666cb39; three-screen mandate). The
   progress screen hands over before paint, so no "plan ready" frame between
   the progression and the plan is ever drawn, and the plan opens at its top. */
test('a produced plan opens by itself at its top, with no frame drawn in between', async ({ page }) => {
  const job = jobRecord('verify-running', { poll_after_ms: 300 });
  await serveJobRecord(page, job);
  await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`, { waitUntil: 'domcontentloaded' });
  const stage = page.locator('[data-screen="progress"]');
  await stage.waitFor({ state: 'visible', timeout: 60_000 });
  await page.evaluate(() => {
    const w = window as unknown as { __states: string[] };
    w.__states = [];
    new MutationObserver(() => {
      const state = document.querySelector('[data-screen="progress"]')?.getAttribute('data-progression-state');
      if (state) w.__states.push(state);
    }).observe(document.body, { subtree: true, attributes: true, childList: true, attributeFilter: ['data-progression-state'] });
  });
  Object.assign(job, jobRecord('succeeded', { job_id: job.job_id }));
  await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 10_000 });
  await expect(stage).toHaveCount(0);
  expect(await page.evaluate(() => (window as unknown as { __states: string[] }).__states)).not.toContain('plan_ready');
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
});
