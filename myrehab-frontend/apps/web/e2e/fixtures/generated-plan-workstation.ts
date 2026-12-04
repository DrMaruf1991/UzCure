import type { Page } from '@playwright/test';
import { mockRehabApi, planJob, PLAN_JOB, PLAN_RESULT, SESSION } from './rehab-generation';

export const WORKSTATION_LOCALES = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;
export const WORKSTATION_VIEWPORTS = [
  { name: 'wide-desktop', width: 1920, height: 1080 },
  { name: 'office-desktop', width: 1440, height: 900 },
  { name: 'common-laptop', width: 1366, height: 768 },
  { name: 'compact-laptop', width: 1280, height: 800 },
  { name: 'chromebook', width: 1180, height: 720 },
  { name: 'landscape-tablet', width: 1024, height: 768 },
  { name: 'portrait-tablet', width: 820, height: 1180 },
] as const;
export type WorkstationScenario = 'short' | 'long' | 'partial-media' | 'read-only' | 'edit-error';
type Dict = Record<string, unknown>;

/** Synthetic variants of the existing API fixture, never a captured patient record.
 * UI locale changes do not translate or regenerate the English clinical document.
 * No day-by-day dates/tasks are invented from phases or days_per_week.
 */
export function workstationResult(scenario: WorkstationScenario): Dict {
  const result = structuredClone(PLAN_RESULT) as unknown as Dict;
  const original = PLAN_RESULT.phases[0];
  const count = scenario === 'long' ? 24 : scenario === 'short' ? 1 : 3;
  const exercises = Array.from({ length: count }, (_, index) => ({
    ...structuredClone(original.exercises[index % original.exercises.length]),
    name: `Synthetic prescription ${index + 1}`,
    origin: 'registry',
    sets: 3,
    reps: 8,
    has_video: false,
    video_url: '',
    media_state: scenario === 'partial-media' && index === 2 ? 'not_required' : 'unavailable',
  }));
  result.phases = [{ ...structuredClone(original), exercises }];
  result.plan_metadata = { ...PLAN_RESULT.plan_metadata, patient_name: 'Synthetic review patient' };
  const states = scenario === 'partial-media'
    ? ['DOCTOR_MAY_ADD', 'DOCTOR_MAY_ADD', 'NOT_REQUIRED']
    : ['DOCTOR_MAY_ADD'];
  result.__meta = {
    ...PLAN_RESULT.__meta,
    safety: {
      ...PLAN_RESULT.__meta.safety,
      media_bindings: exercises.map((_, index) => ({
        claim_path: `phases.0.exercises.${index}`,
        registry_id: `SYNTHETIC-${index + 1}`,
        media_state: states[index % states.length],
        reason: 'Synthetic fixture media state',
        ...(scenario === 'partial-media' && index === 1
          ? { preview_candidate_url: 'https://media.example.invalid/synthetic-review-candidate.mp4' }
          : {}),
      })),
    },
  };
  return result;
}

export async function openWorkstation(
  page: Page,
  options: { locale: typeof WORKSTATION_LOCALES[number]; scenario: WorkstationScenario },
) {
  const result = workstationResult(options.scenario);
  const mutations: Array<{ path: string; body: unknown }> = [];
  const runtimeErrors: string[] = [];
  page.on('pageerror', (error) => runtimeErrors.push(error.message));
  await page.addInitScript((locale) => localStorage.setItem('myrehab_lang', locale), options.locale);
  await mockRehabApi(page, { job: planJob({ result }) });
  await page.route('**/auth/me', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic reviewer' }),
  }));
  if (options.scenario === 'read-only') {
    await page.route('**/auth/session-context', (route) => route.fulfill({
      status: 200, contentType: 'application/json',
      body: JSON.stringify({ ...SESSION, workspace_read_only: true }),
    }));
  }
  // Capture mutation intent and refuse it at the fixture boundary. Reading,
  // navigating, and changing UI locale must never create a paid generation.
  await page.route('**/plans/jobs**', async (route) => {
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
  return { result, mutations, runtimeErrors };
}
