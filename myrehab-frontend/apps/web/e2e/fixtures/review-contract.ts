import type { Page } from '@playwright/test';
import approvable from '../../contracts/plan-review/1.2.0/fixtures/jobs/approvable.json';
import type { PlanReview, ReviewDoseField } from '../../src/lib/plan-review-contract';
import { readPlanReview } from '../../src/lib/plan-review-contract';
import { workstationResult, type WorkstationScenario, WORKSTATION_LOCALES } from './generated-plan-workstation';
import { mockRehabApi, planJob, PLAN_JOB, SESSION } from './rehab-generation';

type Dict = Record<string, unknown>;

/* plan-review/1.2.0: a stated cell carries its value (the exercise's own field). */
const stated = (unit: ReviewDoseField['unit'], value: ReviewDoseField['value']): ReviewDoseField => ({ unit, state: 'stated', value, reason: null });

/** Test-only server projection. Readiness, counts and queue are copied from the
 * pinned approvable contract, never calculated from legacy result text. Passing
 * a workstation scenario selects its explicitly authored dose/media variants.
 * Each stated cell carries the exercise's own value, as the server serves it.
 */
export function syntheticPlanReview(
  result: Dict,
  options: { revision?: number; scenario?: WorkstationScenario } = {},
): PlanReview {
  const review = structuredClone(approvable.review) as PlanReview;
  const revision = options.revision ?? 0;
  review.revision = revision;
  review.readiness.revision = revision;
  review.decision_queue.forEach(item => { item.revision = revision; });
  const phases = result.phases as Array<{ exercises: Dict[] }>;
  review.exercises = phases.flatMap((phase, phaseIndex) => phase.exercises.map((row, exerciseIndex) => {
    const exercise = structuredClone(approvable.review.exercises[0]) as PlanReview['exercises'][number];
    const own = (field: string): ReviewDoseField['value'] => { const value = row[field]; return typeof value === 'number' || typeof value === 'string' ? value : null; };
    for (const [field, cell] of Object.entries(exercise.dose)) if (cell.state === 'stated') cell.value = own(field);
    exercise.path = `phases.${phaseIndex}.exercises.${exerciseIndex}`;
    exercise.registry_id = `SYNTHETIC-${exerciseIndex + 1}`;
    if (options.scenario) {
      // These three dose profiles are authored alongside workstationResult's
      // three source exercises; no production applicability heuristic is used.
      Object.assign(exercise.dose, {
        days_per_week: stated('days_per_week', own('days_per_week')),
        intensity: stated('text', own('intensity')), progression: stated('text', own('progression')), regression: stated('text', own('regression')),
        stop_if_pain_exceeds: stated('nrs_0_10', own('stop_if_pain_exceeds')),
      });
      if (exerciseIndex % 3 === 0) exercise.dose.rest_seconds = stated('second', own('rest_seconds'));
      if (exerciseIndex % 3 === 1) exercise.dose.hold_seconds = stated('second', own('hold_seconds'));
      if (exerciseIndex % 3 === 2) exercise.dose.days_per_week = {
        unit: 'days_per_week', state: 'not_stated_ok', value: null, reason: 'schema_optional',
      };
    }
    if (options.scenario === 'partial-media' && exerciseIndex === 1) {
      exercise.media = { state: 'awaiting_confirmation', status: 'doctor_url_previewable', quarantine_reason: null, candidate_url: 'https://media.example.invalid/synthetic-review-candidate.mp4', delivery_reason: null, label: null, accepted_without_video: false };
    } else if (options.scenario === 'partial-media' && exerciseIndex === 2) {
      exercise.media = { state: 'not_required', status: 'not_required', quarantine_reason: null, candidate_url: null, delivery_reason: null, label: null, accepted_without_video: false };
    }
    return exercise;
  }));
  // Fail fixture setup explicitly if the pinned transport contract changes.
  // This validates structure/revisions only; it does not invent a clinical gate.
  const parsed = readPlanReview({ edit_count: revision, review });
  if (!parsed.available) throw new Error(`Invalid synthetic review fixture: ${parsed.reason}`);
  return review;
}

export async function openReviewContractWorkstation(
  page: Page,
  options: { locale: typeof WORKSTATION_LOCALES[number]; scenario: WorkstationScenario },
) {
  const result = workstationResult(options.scenario);
  const review = syntheticPlanReview(result, { revision: 0, scenario: options.scenario });
  const job = planJob({ result, review });
  const mutations: Array<{ path: string; body: unknown }> = [];
  const runtimeErrors: string[] = [];
  page.on('pageerror', error => runtimeErrors.push(error.message));
  await page.addInitScript(locale => localStorage.setItem('myrehab_lang', locale), options.locale);
  await mockRehabApi(page, { job });
  await page.route('**/auth/me', route => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic reviewer' }),
  }));
  if (options.scenario === 'read-only') {
    await page.route('**/auth/session-context', route => route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ ...SESSION, workspace_read_only: true }),
    }));
  }
  // No mutation is silently accepted: screenshots remain a view of the exact
  // synthetic response, and failed edits cannot masquerade as saved revisions.
  await page.route('**/plans/jobs**', async route => {
    if (route.request().method() === 'GET') return route.fallback();
    const path = new URL(route.request().url()).pathname;
    mutations.push({ path, body: route.request().postDataJSON() });
    return route.fulfill({
      status: options.scenario === 'edit-error' && path.endsWith('/edit') ? 503 : 500,
      contentType: 'application/json',
      body: JSON.stringify({ detail: { code: 'SERVICE_UNAVAILABLE', message: 'Synthetic unavailable response' } }),
    });
  });
  await page.goto(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer?job_id=${PLAN_JOB}`);
  return { result, review, job, mutations, runtimeErrors };
}
