import { expect, test } from '@playwright/test';
import retrievalClock from './fixtures/recorded-progress-retrieval-clock.json';
import { expectProgression, row } from './support/progression';
import { mockRehabApi, planJob, PLAN_JOB, PLAN_RESULT } from './fixtures/rehab-generation';

for (const [language, width, height] of [
  ['en', 1920, 1080], ['ru', 1440, 900], ['uz', 1366, 768], ['uz-Cyrl', 390, 844],
] as const) {
  test(`reference design preserves live plan and controls: ${language} ${width}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height });
    await page.addInitScript((value) => localStorage.setItem('myrehab_lang', value), language);
    await mockRehabApi(page, { job: planJob({ output_language: language }) });
    const writes: string[] = [];
    page.on('request', (request) => { if (request.method() === 'POST') writes.push(request.url()); });
    await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
    const planDoc = page.getByTestId('plan-workspace');
    await expect(planDoc).toBeVisible();
    await expect(planDoc.locator('#plan-band-title')).toContainText(PLAN_RESULT.plan_metadata.diagnosis_short);
    /* The owner's reference (2026-09-28): the plan's figures as one strip of at
       most six, each a number or word the plan record states. */
    const tiles = await planDoc.locator('[data-plan-tile]').count();
    expect(tiles).toBeGreaterThanOrEqual(4);
    expect(tiles).toBeLessThanOrEqual(6);
    await expect(planDoc.locator('[data-section-item="meds"]')).toHaveCount(PLAN_RESULT.medication_schedule.length);
    await expect(planDoc.locator('[data-ddi]')).toHaveCount(PLAN_RESULT.drug_interactions.length);
    await expect(planDoc.locator('#meds-body')).toBeVisible();
    /* A multi-phase plan draws its timeline at the head of the plan. */
    await expect(planDoc.locator('[data-plan-timeline]')).toBeVisible();
    // Disclosure is local UI state: it must not regenerate or save the plan.
    const medications = planDoc.locator('#meds [data-section-toggle]');
    await medications.click();
    await expect(planDoc.locator('#meds-body')).toBeHidden();
    await medications.click();
    await expect(planDoc.locator('#meds-body')).toBeVisible();
    expect(writes).toEqual([]);
    await page.evaluate(() => document.fonts.ready);
    const overflow = await page.evaluate(() => ({ width: window.innerWidth, document: document.documentElement.scrollWidth }));
    expect(overflow.document).toBeLessThanOrEqual(overflow.width);
    await testInfo.attach('implemented-reference', { body: await page.screenshot({ fullPage: true }), contentType: 'image/png' });
  });
}

test('the plan title keeps its governed type role through the application CSS cascade', async ({ page }) => {
  await mockRehabApi(page, { job: planJob() });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  /* The diagnosis names the plan inside the page ("Clinical plan composer" is
     the page title): the composer panels' title role (title-h6), one size
     across desktops. */
  const heading = page.getByTestId('plan-workspace').locator('#plan-band-title');
  await expect(heading).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  for (const [width, height] of [[1920, 1080], [1440, 900], [1366, 768], [390, 844]]) {
    await page.setViewportSize({ width, height });
    /* The title is the governed page-title role (--type-page-title-size), not a
       hand-tuned clamp: one size across desktops, set by the type scale. */
    const measured = await heading.evaluate((element) => {
      const style = getComputedStyle(element);
      const probe = document.createElement('span');
      probe.style.fontSize = 'var(--type-title-h6-size)';
      element.appendChild(probe);
      const expected = parseFloat(getComputedStyle(probe).fontSize);
      probe.remove();
      const expectedWeight = getComputedStyle(document.documentElement).getPropertyValue('--type-title-h6-weight').trim();
      return { size: parseFloat(style.fontSize), weight: style.fontWeight, maxWidth: style.maxWidth, expected, expectedWeight };
    });
    expect(measured.size, `${width}px viewport: ${JSON.stringify(measured)}`).toBe(measured.expected);
    expect(measured.weight).toBe(measured.expectedWeight);
    expect(Number.isFinite(parseFloat(measured.maxWidth))).toBe(true);
  }
});

/* Block and Caution are both alerts, and every alert is red (owner rule
   2026-10-05, lib/alert-severity); the word and the mark still tell them apart. */
test('reference interaction badges distinguish Block, Caution and OK', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const interactions = ['Block', 'Caution', 'OK'].map((severity) => ({
    title: `Synthetic ${severity} interaction`, severity,
    description: 'Synthetic display contract, not a clinical recommendation.', source: 'fixture',
  }));
  await mockRehabApi(page, { job: planJob({ result: { ...PLAN_RESULT, drug_interactions: interactions } }) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const badges = [];
  const marks = [];
  for (const [severity, tone, label] of [['Block', 'danger', 'Do not proceed'], ['Caution', 'danger', 'Caution'], ['OK', 'neutral', 'No conflict']] as const) {
    const row = page.locator('[data-ddi]').filter({ hasText: `Synthetic ${severity} interaction` });
    await expect(row).toBeVisible();
    const badge = row.locator('[data-ddi-severity]');
    await expect(badge).toHaveText(label);
    await expect(row).toHaveAttribute('data-ddi', tone);
    await expect(badge).toHaveAttribute('data-ddi-severity', tone);
    /* Align UI stroke badge: the status is carried by the icon's colour. */
    badges.push(await badge.locator('[data-icon]').evaluate((element) => getComputedStyle(element).color));
    marks.push(await badge.locator('[data-icon]').getAttribute('data-icon'));
  }
  expect(badges[0]).toBe(badges[1]);
  expect(badges[2]).not.toBe(badges[0]);
  expect(new Set(marks).size).toBe(3);
});

test('reference caution verdict uses the caution surface', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' });
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: planJob({ verdict: 'caution', result: { ...PLAN_RESULT, verdict: 'caution' } }) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  /* The verdict is the first of the plan's figures, marked by its tone (the caution icon). */
  const verdict = page.locator('[data-plan-verdict]');
  await expect(verdict.locator('[data-plan-tile="verdict"]')).toHaveText('With caution');
  const paint = await verdict.evaluate((element) => {
    const probe = document.createElement('span');
    probe.className = 'text-warning';
    element.appendChild(probe);
    const expected = getComputedStyle(probe).color;
    probe.remove();
    return { icon: getComputedStyle(element.querySelector('[data-icon]')!).color, expected };
  });
  expect(paint.icon).toBe(paint.expected);
});

test('phase criteria preserve readable sentence typography', async ({ page }) => {
  await mockRehabApi(page, { job: planJob() });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const prose = page.locator('[data-phase-criterion]').first().locator('[data-clinical-text]');
  await expect(prose).toHaveText(PLAN_RESULT.phases[0].entry_criteria);
  const style = await prose.evaluate((element) => ({ size: parseFloat(getComputedStyle(element).fontSize), transform: getComputedStyle(element).textTransform, root: parseFloat(getComputedStyle(document.documentElement).fontSize) }));
  expect(style.transform).toBe('none');
  expect(style.size).toBe(14);
});

test('structured evidence renders every value with readable field labels', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  const claim = { medication: 'Synthetic medicine', dose_times: ['07:00'], evidence_pmids: [], notes: '', custom_observation: { recorded: false, count: 0 } };
  await mockRehabApi(page, { job: planJob({ result: { ...PLAN_RESULT, claim_provenance: [{ claim_text: JSON.stringify(claim), claim_path: 'medication_schedule.0', grounding_source: 'patient_context', evidence_pmids: [] }] } }) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const evidence = page.locator('#claims');
  /* The per-statement evidence opens on demand (plan-workspace DEFAULT_CLOSED)
     and a section's body mounts on first open (PlanSection, 9134b069), so
     nothing of it is in the page until the doctor opens it. This spec read
     the hidden body that was mounted before; it opens the section, as the
     doctor does, and reads what is shown. */
  const toggle = evidence.locator('[data-section-toggle="claims"]');
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await toggle.click();
  await expect(evidence.getByText('Synthetic medicine', { exact: true })).toBeVisible();
  await expect(evidence).toContainText('Synthetic medicine');
  await expect(evidence).toContainText('Dose times');
  await expect(evidence).not.toContainText('dose_times');
  await expect(evidence.locator('[data-claim-field-label]')).toContainText(['Medication', 'Dose times', 'Evidence', 'Notes', 'Custom observation', 'Recorded', 'Count']);
  await expect(evidence).toContainText('07:00');
  await expect(evidence).toContainText('0');
  await expect(evidence).toContainText('No');
});

test('withheld attention names the original draft section instead of raw paths', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job: planJob({ escalation_reasons: ['Withheld after verification: medication_schedule.1', 'Withheld after verification: emergency_action'] }) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  const attention = page.locator('#plan-attention');
  await expect(attention).toContainText('Medication schedule');
  await expect(attention).toContainText('original draft');
  await expect(attention).not.toContainText('medication_schedule.1');
  // A withholding recorded against a field the plan no longer has (the
  // emergency action, removed 2026-10-01) names no place on the screen.
  await expect(attention).not.toContainText('Emergency action');
  await expect(attention).not.toContainText('emergency_action');
});

test('clinical phase clock includes retrieval and deterministic work once', async ({ page }) => {
  await mockRehabApi(page, { job: planJob({ ...retrievalClock, result: null, error: 'claim_unverified' }) });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  /* The constructing work (retrieval, exercise matching, authoring and the
     deterministic prescription check) ran 07:02:12.950-07:04:32.026: 2:19,
     each stage counted once. The rebuilt screen states a time per stage. */
  const condition = await expectProgression(page, (c) => c.state, 'settled');
  const constructing = ['retrieve_evidence', 'match_exercises', 'author_grounded_rehabilitation_plan', 'validate_prescriptions'].map((id) => row(condition, id).time);
  expect(constructing.every((time) => time.kind === 'measured'), JSON.stringify(constructing)).toBe(true);
  const seconds = constructing.reduce((sum, time) => sum + (time.kind === 'measured' ? time.seconds : 0), 0);
  expect(Math.round(seconds)).toBe(139);
  await expect(page.locator('[data-clinical-stage="retrieve_evidence"] [data-phase-time]')).toHaveText('0:11');
});

test('plan accessibility legends stay inside the workspace scroll container', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockRehabApi(page, { job: planJob() });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.getByTestId('plan-workspace')).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  const layout = await page.evaluate(() => {
    const workspace = document.querySelector('[data-rehab-workflow]')!;
    return { viewport: innerHeight, document: document.documentElement.scrollHeight, client: workspace.clientHeight, content: workspace.scrollHeight };
  });
  expect(layout.content).toBeGreaterThan(layout.client);
  expect(layout.document).toBeLessThanOrEqual(layout.viewport + 1);
});
