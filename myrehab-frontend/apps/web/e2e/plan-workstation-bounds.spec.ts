import { expect, test } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB } from './fixtures/rehab-generation';
import { syntheticPlanReview } from './fixtures/review-contract';

/* THE WORKSTATION'S BOUNDS AND GATES, measured on a job that carries what Astra's
 * phase-1b re-check found on the deployed shell (2026-10-17, web eac77cc8):
 * a status notice above the card, two server blockers (one naming two blank
 * paths), and a short first section. Fixture job, no provider. */
test.describe.configure({ mode: 'parallel' });

function blockedJob() {
  const result = structuredClone(planJob().result);
  const review = syntheticPlanReview(result, { revision: 0 });
  review.readiness.blockers = [
    { reason: 'REQUIRED_SECTION_BLANK', details: { paths: ['plan_metadata.diagnosis_short', 'safety_alerts'] }, resolution: 'edit' },
    { reason: 'NO_EXERCISE', details: {}, resolution: 'edit' },
  ];
  review.readiness.approvable = false;
  review.readiness.ready_for_decision = true;
  review.decision_queue = [{
    allowed_actions: ['edit'], blocking_reason: 'REQUIRED_SECTION_BLANK', blocks_approval: true, code: 'REQUIRED_SECTION_BLANK',
    current_decision: null, details: { paths: ['plan_metadata.diagnosis_short', 'safety_alerts'] }, finding_ids: [], gate: 'editable_field',
    id: 'required_content_REQUIRED_SECTION_BLANK', kind: 'required_content', outcome: null, revision: 0, severity: 'attention',
    targets: ['plan_metadata.diagnosis_short', 'safety_alerts'],
  }];
  return planJob({ result, review, outcome: 'stopped_technical' });
}

async function open(page: import('@playwright/test').Page, width: number, height: number, job = blockedJob()) {
  await page.setViewportSize({ width, height });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
  await mockRehabApi(page, { job });
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await expect(page.locator('[data-screen="plan"]')).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  if ((job as Record<string, unknown>).outcome === 'stopped_technical') await expect(page.locator('[data-plan-technical-stop]')).toBeVisible();
}

const bounds = (page: import('@playwright/test').Page) => page.evaluate(() => {
  const rail = document.querySelector('[data-plan-review-panel]') as HTMLElement;
  const bar = document.querySelector('[data-plan-decision-bar]') as HTMLElement;
  return { railBottom: rail.getBoundingClientRect().bottom, railTop: rail.getBoundingClientRect().top, barTop: bar.getBoundingClientRect().top, scrollY: window.scrollY };
});

for (const [width, height] of [[1920, 1080], [1600, 900], [1440, 900]] as Array<[number, number]>) {
  test(`R-1b: with a status notice above the card the review panel ends above the decision bar at scroll 0, ${width}x${height}`, async ({ page }) => {
    await open(page, width, height);
    const at0 = await bounds(page);
    expect(at0.scrollY).toBe(0);
    expect(at0.railBottom, JSON.stringify(at0)).toBeLessThanOrEqual(at0.barTop + 1);
    await page.mouse.wheel(0, 400);
    await page.waitForTimeout(200);
    const scrolled = await bounds(page);
    expect(scrolled.railBottom, JSON.stringify(scrolled)).toBeLessThanOrEqual(scrolled.barTop + 1);
  });
}

for (const [width, height] of [[1366, 768], [1280, 800]] as Array<[number, number]>) {
  test(`R-2b: the open drawer ends above the decision bar, ${width}x${height}`, async ({ page }) => {
    await open(page, width, height);
    await page.locator('[data-plan-rail-toggle]').click();
    await expect(page.locator('[data-plan-review-panel]')).toHaveAttribute('data-plan-rail-open', 'true');
    const geometry = await bounds(page);
    expect(geometry.railBottom, JSON.stringify(geometry)).toBeLessThanOrEqual(geometry.barTop);
  });

  test(`K-2b: Escape from inside the drawer returns focus to the toggle, ${width}x${height}`, async ({ page }) => {
    await open(page, width, height);
    const toggle = page.locator('[data-plan-rail-toggle]');
    await toggle.click();
    const inside = page.locator('[data-plan-review-panel] [data-rail-blocker]').first();
    await inside.focus();
    await expect(inside).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(page.locator('[data-plan-review-panel]')).toHaveAttribute('data-plan-rail-open', 'false');
    await expect(toggle).toBeFocused();
  });
}

test('R-3b: the disabled Approve control is described by every server blocker, drawer closed', async ({ page }) => {
  await open(page, 1366, 768);
  const approve = page.locator('[data-bar-action="approve"]');
  await expect(approve).toBeDisabled();
  const described = (await approve.getAttribute('aria-describedby')) ?? '';
  const ids = described.split(/\s+/).filter(Boolean);
  expect(ids.length, described).toBeGreaterThanOrEqual(2);
  for (const id of ids) await expect(page.locator(`[id="${id}"]`), id).toHaveCount(1);
  const named = await page.locator('[data-approve-blockers] [data-review-resolution]').allInnerTexts();
  expect(named.length).toBeGreaterThanOrEqual(2);
  expect(named.join(' ').trim().length).toBeGreaterThan(0);
});

test('A-1b: a blocker naming two blank paths reaches each of them; the header field is focused and marked', async ({ page }) => {
  await open(page, 1920, 1080);
  const links = page.locator('[data-rail-blocker="REQUIRED_SECTION_BLANK"]');
  await expect(links).toHaveCount(2);
  await expect(links.nth(1)).toHaveAttribute('data-rail-blocker-target', 'safety_alerts');
  await links.first().click();
  const title = page.locator('#plan-band-title');
  await expect(title).toBeFocused();
  await expect(title).toHaveAttribute('data-plan-jump-target', '');
});

test('S-1: a section scrolled to its own anchor is the current one, whatever its height', async ({ page }) => {
  await open(page, 1920, 1080, planJob());
  for (const id of ['overview', 'goals', 'phases']) {
    await page.locator(`[data-plan-nav="${id}"]`).click();
    await page.waitForTimeout(250);
    await expect(page.locator(`[data-plan-nav="${id}"]`), id).toHaveAttribute('aria-current', 'location');
  }
});

test('N-1: the technical-stop notice is a title line over a body line', async ({ page }) => {
  await open(page, 1440, 900);
  const display = await page.locator('[data-plan-technical-stop]').evaluate((notice) => getComputedStyle(notice.firstElementChild as Element).display);
  expect(display).toBe('block');
});

test('G-2: the glance holds only what the record holds, in both directions', async ({ page }) => {
  type Dict = Record<string, unknown>;
  const base = planJob().result as Dict;
  const named = (base.phases as Dict[]).some((phase) => typeof phase.phase_name === 'string' && phase.phase_name);
  const full = planJob({ result: { ...structuredClone(base), goals: [{ kind: 'primary', text: 'Walk 400 m without rest' }], reassessment: ['Reassess gait at week 2'] } });
  const stripped = planJob({ result: { ...structuredClone(base), goals: [], reassessment: [], phases: (structuredClone(base.phases) as Dict[]).map((phase) => ({ ...phase, phase_name: '' })) } });
  await open(page, 1920, 1080, full);
  const glance = page.locator('[data-plan-glance]');
  await expect(glance.locator('[data-plan-glance-cell="goal"]')).toHaveCount(1);
  await expect(glance.locator('[data-plan-glance-cell="monitoring"]')).toHaveCount(1);
  await expect(glance.locator('[data-plan-glance-cell="phases"]')).toHaveCount(named ? 1 : 0);
  await expect(glance.locator('[data-plan-glance-state]')).toHaveCount(0);
  await mockRehabApi(page, { job: stripped });
  await page.reload();
  await expect(page.locator('[data-screen="plan"]')).toBeVisible();
  await expect(page.locator('[data-plan-glance-cell="goal"]')).toHaveCount(0);
  await expect(page.locator('[data-plan-glance-cell="monitoring"]')).toHaveCount(0);
  await expect(page.locator('[data-plan-glance-cell="phases"]')).toHaveCount(0);
  // an unnamed phase is still counted in the head's figures: the record holds it
  await expect(page.locator('[data-head-count="planPhaseCountLower"]')).toHaveCount(1);
});

for (const [width, height] of [[1366, 768], [1280, 800]] as Array<[number, number]>) {
  test(`R-2d: at the pane's end the open drawer still ends above the released decision bar, ${width}x${height}`, async ({ page }) => {
    await open(page, width, height);
    await page.evaluate(() => {
      const main = document.querySelector('[data-plan-main]') as HTMLElement;
      let pane: HTMLElement | null = main.parentElement;
      while (pane && pane !== document.body) { const o = getComputedStyle(pane).overflowY; if ((o === 'auto' || o === 'scroll') && pane.scrollHeight > pane.clientHeight) break; pane = pane.parentElement; }
      if (pane && pane !== document.body) pane.scrollTop = pane.scrollHeight; else window.scrollTo(0, document.documentElement.scrollHeight);
    });
    await page.waitForTimeout(250);
    await page.locator('[data-plan-rail-toggle]').click();
    await expect(page.locator('[data-plan-review-panel]')).toHaveAttribute('data-plan-rail-open', 'true');
    await page.waitForTimeout(150);
    const geometry = await bounds(page);
    expect(geometry.railBottom, JSON.stringify(geometry)).toBeLessThanOrEqual(geometry.barTop);
    const hit = await page.evaluate(() => {
      const approve = document.querySelector('[data-bar-action="approve"]') as HTMLElement | null;
      const r = approve ? approve.getBoundingClientRect() : new DOMRect();
      const el = approve ? document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2) : null;
      const ws = document.querySelector('[data-plan-workstation]') as HTMLElement;
      const describe = (node: Element | null) => node ? `${node.tagName}${[...node.attributes].filter((a) => a.name.startsWith('data-')).map((a) => `[${a.name}=${a.value}]`).join('')}.${(node as HTMLElement).className.toString().slice(0, 60)}` : 'none';
      const bar = document.querySelector('[data-plan-decision-bar]') as HTMLElement;
      return { ok: !!approve && !!el && bar.contains(el), el: describe(el), approve: { top: r.top, bottom: r.bottom }, inset: ws.style.getPropertyValue('--plan-bar-inset'), barH: ws.style.getPropertyValue('--plan-bar-h'), rail: (document.querySelector('[data-plan-review-panel]') as HTMLElement).getBoundingClientRect().bottom, innerH: window.innerHeight };
    });
    expect(hit.ok, JSON.stringify(hit)).toBe(true);
  });
}

test('PR-1 / P-1b: print shows every glance value in full and the plan takes the page width', async ({ page }) => {
  await open(page, 1920, 1080, planJob());
  await page.emulateMedia({ media: 'print' });
  const print = await page.evaluate(() => {
    const texts = [...document.querySelectorAll<HTMLElement>('[data-plan-glance-text]')];
    const clipped = texts.filter((el) => el.scrollHeight > el.clientHeight + 1).length;
    const clamp = texts.length ? getComputedStyle(texts[0]).getPropertyValue('-webkit-line-clamp') : '';
    const main = document.querySelector('main') as HTMLElement;
    return { clipped, clamp, mainWidth: main.getBoundingClientRect().width, page: document.documentElement.clientWidth };
  });
  expect(print.clipped, JSON.stringify(print)).toBe(0);
  expect(print.clamp === 'none' || print.clamp === '' || print.clamp === 'unset').toBe(true);
  expect(print.mainWidth / print.page, JSON.stringify(print)).toBeGreaterThan(0.9);
});

test('OR-1..4: no filler outside the glance - a lighter day, a title, a concern or a dose the record does not hold draws nothing', async ({ page }) => {
  type Dict = Record<string, unknown>;
  const base = planJob().result as Dict;
  const meta = structuredClone(base.plan_metadata) as Dict;
  const withAll = planJob({ result: { ...structuredClone(base), plan_metadata: { ...meta, reward_day: 'Sunday', diagnosis_short: 'Synthetic diagnosis for this fixture' } } });
  const without = planJob({ result: { ...structuredClone(base), plan_metadata: { ...meta, reward_day: '', diagnosis_short: '' } } });
  await open(page, 1920, 1080, withAll);
  await expect(page.locator('[data-recorded-field="plan_metadata.reward_day"]')).toHaveCount(1);
  await expect(page.locator('[data-recorded-field="plan_metadata.reward_day"]')).toContainText('Sunday');
  await expect(page.locator('#plan-band-title')).toContainText('Synthetic diagnosis for this fixture');
  await mockRehabApi(page, { job: without });
  await page.reload();
  await expect(page.locator('[data-screen="plan"]')).toBeVisible();
  await expect(page.locator('[data-recorded-field="plan_metadata.reward_day"]')).toHaveCount(0);
  const title = (await page.locator('#plan-band-title').innerText()).trim();
  expect(title, 'the band names the region, never a status sentence').not.toMatch(/review/i);
  const dashes = await page.locator('[data-plan-workstation] [data-exercise-row], [data-plan-workstation] [data-plan-item-path]').evaluateAll((rows) => rows.filter((row) => /(^|\s)—(\s|$)/.test((row as HTMLElement).innerText)).length);
  expect(dashes).toBe(0);
  const body = await page.locator('[data-plan-workstation]').innerText();
  expect(body).not.toContain('Not stated');
});

test('OR-2f: the concern cell holds the record concern words, and nothing when the record concern is blank', async ({ page }) => {
  type Dict = Record<string, unknown>;
  const withConcern = (concern: string) => {
    const job = planJob();
    const meta = (job.result as Dict).__meta as Dict;
    const artifact = (meta.artifact ??= {}) as Dict;
    artifact.safety_review = { state: 'ACUTE_ACTIVATION_REVIEW', reason: '', concerns: [{ rule_id: 'RULE_1', state: 'PRESENT', currency: 'CURRENT_UNRESOLVED', concern, supporting_evidence: [], required_action: 'Assess before exercise.', reassessment_criteria: [], missing_information: [] }], blocking_missing_facts: [], contradictions: [] };
    return job;
  };
  await open(page, 1920, 1080, withConcern('Chest pain at rest this morning'));
  await expect(page.locator('[data-plan-glance-cell="concern"] [data-plan-glance-text]')).toHaveText(/Chest pain at rest this morning/);
  await mockRehabApi(page, { job: withConcern('') });
  await page.reload();
  await expect(page.locator('[data-screen="plan"]')).toBeVisible();
  await expect(page.locator('[data-plan-glance-cell="concern"]')).toHaveCount(0);
  // the acute record itself is still stated, by its own record, in the safety bar
  const bar = page.locator('#plan-safety-bar');
  if (await bar.getAttribute('open') === null) await bar.locator('[data-plan-safety-toggle]').click();
  await expect(page.locator('[data-safety-review]')).toHaveCount(1);
  await expect(page.locator('[data-concern-unworded]')).toHaveCount(1);
});

test('S-6d: the medicines-the-case-names callout lists the record and carries no advisory sentence', async ({ page }) => {
  type Dict = Record<string, unknown>;
  const base = planJob().result as Dict;
  const facts = (structuredClone((base.case_facts as Dict[] | undefined) ?? []) as Dict[]).concat([{ fact_id: 'fact-med-x', category: 'medication', text: 'Synthetic medicine 12 mg once daily', quote: 'Synthetic medicine 12 mg once daily' }]);
  await open(page, 1920, 1080, planJob({ result: { ...structuredClone(base), case_facts: facts } }));
  const callout = page.locator('[data-med-compare]');
  if (await callout.count()) {
    const text = await callout.innerText();
    expect(text).not.toMatch(/before approving|cannot confirm|compare them/i);
    expect(text).toContain('Synthetic medicine');
  }
  await expect(page.locator('[data-plan-workstation]')).not.toContainText('no plan-level contraindication list');
});

test('F-2: an editable_field task is headed by its own gate and offers no Decide control', async ({ page }) => {
  await open(page, 1920, 1080);
  const bar = page.locator('#plan-safety-bar');
  if (await bar.getAttribute('open') === null) await bar.locator('[data-plan-safety-toggle]').click();
  const task = page.locator('[data-review-task="required_content_REQUIRED_SECTION_BLANK"]');
  await expect(task).toHaveCount(1);
  await expect(task).toHaveAttribute('data-review-task-gate', 'editable_field');
  await expect(task.locator('[data-review-task-decision]')).toHaveCount(0);
  await expect(task.locator('[data-acute-permit], [data-review-decide], [data-review-task-decide]')).toHaveCount(0);
  await expect(page.locator('#plan-review-queue-title')).toHaveText('To complete in the plan');
});

test('F-3: the record abstention reason is stated once as a sentence, not five times', async ({ page }) => {
  type Dict = Record<string, unknown>;
  const base = planJob().result as Dict;
  const reason = 'No verified plan could be completed within the processing limit for this synthetic case.';
  const result = { ...structuredClone(base), abstention_reason: reason, findings: [...((base.findings as Dict[]) ?? []), { finding_id: 'f-limit', code: 'GENERATION_DRAFT_JOB_LIMIT', outcome: 'DOCTOR_ATTENTION', detail: reason, row: false, claim_path: '' }] } as Dict;
  await open(page, 1920, 1080, planJob({ result, outcome: 'stopped_technical' }));
  const bar = page.locator('#plan-safety-bar');
  if (await bar.getAttribute('open') === null) await bar.locator('[data-plan-safety-toggle]').click();
  const text = await page.locator('[data-plan-workstation]').innerText();
  const occurrences = text.split(reason).length - 1;
  expect(occurrences, 'the abstention sentence is drawn once (the alert)').toBe(1);
  await expect(page.locator('[data-plan-abstention]')).toContainText(reason);
  await expect(page.locator('[data-plan-verdict-reason]')).toHaveCount(0);
});
