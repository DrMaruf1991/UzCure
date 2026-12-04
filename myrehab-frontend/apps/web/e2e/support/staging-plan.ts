/**
 * THE FOUR REAL STAGING PLANS, SERVED LOCALLY (roots ledger 2026-10-11, UI).
 *
 * e2e/fixtures/staging-2026-10-11/{hip,tka,stroke,ards}.json are the exact
 * GET /api/plans/jobs/{id} bodies staging (web afa8373c, engine 61743d54, host
 * af85e149) served on 2026-10-11 for the four audit plans: synthetic cases,
 * no patient name in the record. They are the evidence the UI roots were
 * measured on; these specs replay them through the real built screen.
 *
 * Only what the plan screen asks for is answered. Every write is recorded and
 * answered as the server would (an edit numbers the next revision); nothing
 * reaches a real API. The session and the reviewer are synthetic.
 */
import { readFileSync } from 'node:fs';
import path from 'node:path';

import type { Page } from '@playwright/test';

export const STAGING_PLANS = ['hip', 'tka', 'stroke', 'ards'] as const;
export type StagingPlan = (typeof STAGING_PLANS)[number];
type Dict = Record<string, unknown>;

const FOLDER = path.join(__dirname, '..', 'fixtures', 'staging-2026-10-11');

/** A fresh copy of the job body staging served. */
export function stagingJob(plan: StagingPlan): Dict {
  return JSON.parse(readFileSync(path.join(FOLDER, `${plan}.json`), 'utf8')) as Dict;
}

/**
 * THE SAME FOUR STORED STAGING JOBS, READ THROUGH THE RELEASE ENGINE
 * (e2e/fixtures/release-b-2026-10-11). Each is the staging body above with
 * `result` and `review` replaced by what the release's own read path returns
 * for the stored result: routes._clinical_result_view + review_contract
 * .build_review, run by staging-probes/_e1/reproject.py in the engine worktree
 * claude/release-20261011b (e1d8d42); `result` and `review` re-read through
 * engine c076868 (plan-review/1.2.0: UI-R9 decisions only, everything else in
 * review.notes; root 4.1 findings[i].row; catalogue finding details), the
 * staging presentation statement kept (the reprojection carries none);
 * `outcome` is the persisted vocabulary (draft_incomplete: no four-language
 * completion). This is what the doctor's screen reads once the release is
 * deployed: 1 decision per plan (the acute review).
 */
export function releaseJob(plan: StagingPlan): Dict {
  return JSON.parse(readFileSync(path.join(__dirname, '..', 'fixtures', 'release-b-2026-10-11', `${plan}.json`), 'utf8')) as Dict;
}

const isDict = (value: unknown): value is Dict => !!value && typeof value === 'object' && !Array.isArray(value);

/**
 * THE SAME STORED PLAN, READ IN ENGLISH (LANG-2, engine c076868). hip, tka and
 * stroke were requested in uz, ru and uz-Cyrl and their presentations are
 * UNVERIFIED, so read as requested they are a not-ready state with no plan
 * body (plan-review-language.spec.ts asserts that). The English master is the
 * read the server serves for an English request or an explicit
 * ?presentation_language=en; specs about the plan BODY (its rows, its fields,
 * its controls) read that one. Only the presentation statement changes.
 */
export function asEnglishRead(job: Dict): Dict {
  const copy = structuredClone(job);
  const presentation = ((copy.result as Dict).__meta as Dict).presentation as Dict;
  Object.assign(presentation, {
    requested_language: 'en', requested_view_language: 'en', displayed_language: 'en',
    requested_state: 'READY', view_state: 'READY', fallback: null, not_ready: null,
  });
  return copy;
}

/** The host's patient summary (host fix UI-R6): the identity the record holds,
    never model text. Synthetic values, keyed to the job's own patient id. */
export function withPatientSummary(job: Dict, summary: Partial<{ display_name: string; date_of_birth: string | null; sex: string | null }> = {}): Dict {
  return { ...job, patient: { id: job.patient_id, display_name: 'Synthetic Patient Record', date_of_birth: '1958-04-02', sex: 'female', ...summary } };
}

/** Model-written identity in plan_metadata, which the screen must never print
    as the patient (UI-R6): a name and id that differ from the record's. */
export function withModelWrittenIdentity(job: Dict): Dict {
  const copy = structuredClone(job);
  const result = copy.result as Dict;
  result.plan_metadata = { ...(result.plan_metadata as Dict), patient_name: 'Model Written Name', patient_id: 'MODEL-77' };
  return copy;
}

const TEXT_FIELDS = new Set(['intensity', 'progression', 'regression']);

/**
 * THE ENGINE'S UI-R2 DOSE CONTRACT on a real plan: every field carries
 * `{value, state, unit}`; a stated field carries its value; a blank text field
 * the prescription allows to stay blank is `not_stated_ok`, no longer
 * `missing`. Derived from the served plan itself (never invented values): the
 * value is the exercise's own field, the states the served ones except that
 * reclassification.
 */
export function withValueContract(job: Dict): Dict {
  const copy = structuredClone(job);
  const result = copy.result as Dict;
  const phases = (result.phases as Dict[]) ?? [];
  const review = copy.review as Dict;
  for (const exercise of (review.exercises as Dict[]) ?? []) {
    const [, phase, , index] = String(exercise.path).split('.');
    const row = ((phases[Number(phase)]?.exercises as Dict[]) ?? [])[Number(index)] ?? {};
    for (const [field, raw] of Object.entries(exercise.dose as Dict)) {
      const dose = raw as Dict;
      if (dose.state === 'stated') dose.value = row[field] ?? null;
      else if (dose.state === 'missing' && TEXT_FIELDS.has(field)) dose.state = 'not_stated_ok';
    }
  }
  return copy;
}

export const SYNTHETIC_SESSION = {
  authenticated: true, user_id: 1, role: 'doctor', current_clinic_id: 1, current_clinic_slug: 'qa',
  workspace_context_available: true, workspace_read_only: false, workspace_session: true, specialty_required: false,
  csrf_token: 'fixture-session-csrf-token', preferred_language: 'en', access_expires_at: '2099-01-01T00:00:00Z',
};

export type ServedPlan = { job: Dict; edits: Dict[]; unhandled: string[] };

/** Bump every revision the review contract binds to (readPlanReview checks them all). */
function atRevision(job: Dict, revision: number): Dict {
  const review = job.review as Dict;
  if (isDict(review)) {
    review.revision = revision;
    if (isDict(review.readiness)) review.readiness.revision = revision;
    for (const task of (review.decision_queue as Dict[]) ?? []) task.revision = revision;
  }
  job.edit_count = revision;
  return job;
}

/**
 * Serve one staging job to the composer. `onEdit` may adjust the next served
 * job (for instance a server re-projection); by default an edit stores the
 * edited result, numbers the next revision and marks each saved dose field
 * stated with its value.
 */
export async function serveStagingPlan(page: Page, initial: Dict, options: { language?: string } = {}): Promise<ServedPlan> {
  const served: ServedPlan = { job: structuredClone(initial), edits: [], unhandled: [] };
  const jobId = String(initial.job_id);
  const language = options.language ?? 'en';
  await page.addInitScript((lang) => {
    try { localStorage.setItem('myrehab_lang', lang); localStorage.setItem('uzcure.lang', lang); } catch { /* storage unavailable */ }
  }, language);
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url());
    const pathName = url.pathname.replace(/^\/api/, '');
    const method = route.request().method();
    const json = (body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (pathName === '/auth/session-context') return json({ ...SYNTHETIC_SESSION, preferred_language: language });
    if (pathName === '/auth/me') return json({ id: 1, role: 'doctor', full_name: 'Synthetic Reviewer', onboarding_completed: true, current_clinic_id: 1, current_clinic_slug: 'qa', has_clinic_access: true, is_doctor_verified: true, membership_status: 'active' });
    if (pathName === '/inbox/unread-count') return json({ unread_count: 0, unresolved_alert_count: 0, by_severity: {} });
    if (pathName === `/plans/jobs/${jobId}` && method === 'GET') return json(served.job);
    if (pathName === `/plans/jobs/${jobId}/presentations/refresh`) return json(null);
    if (pathName === `/plans/jobs/${jobId}/edit` && method === 'POST') {
      const body = route.request().postDataJSON() as Dict;
      served.edits.push(body);
      const next = structuredClone(served.job);
      next.result = body.edited_result as Dict;
      const revision = Number(served.job.edit_count ?? 0) + 1;
      const review = next.review as Dict;
      const phases = ((next.result as Dict).phases as Dict[]) ?? [];
      for (const exercise of (review.exercises as Dict[]) ?? []) {
        const [, phase, , index] = String(exercise.path).split('.');
        const row = ((phases[Number(phase)]?.exercises as Dict[]) ?? [])[Number(index)] ?? {};
        for (const [field, raw] of Object.entries(exercise.dose as Dict)) {
          const dose = raw as Dict;
          const value = row[field];
          if (dose.state === 'missing' && value !== null && value !== undefined && value !== '') Object.assign(dose, { state: 'stated', value });
        }
      }
      served.job = atRevision(next, revision);
      return json({ job_id: jobId, edit_count: revision, status: served.job.status });
    }
    if (pathName === '/plans/jobs' && method === 'GET') return json({ items: [] });
    served.unhandled.push(`${method} ${pathName}`);
    return route.fulfill({ status: 404, contentType: 'application/json', body: '{}' });
  });
  return served;
}

export async function openStagingPlan(page: Page, job: Dict) {
  await page.goto(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer?job_id=${job.job_id}`);
  await page.locator('[data-testid="plan-workspace"]').waitFor({ state: 'visible', timeout: 30_000 });
  /* The plan's head is drawn by every version of the screen; rows may sit on another tab. */
  await page.locator('#plan-band-title').waitFor({ state: 'visible', timeout: 30_000 });
}
